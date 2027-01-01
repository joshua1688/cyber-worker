"""定点修补（targeted repair）：查过网的回答里数字、排名、出处对不上的句子一次找全，只改这几句，不整份重写。

只问一次模型、有时限；改得不合格的（多出没依据的、删掉数以后句子残了）、来不及改的，原句留着，
没查到出处的几处在回答末尾合成一句说清，正文里不插注。急救、就医提醒的句子不动。
"""
from __future__ import annotations

import itertools
import re
from collections.abc import Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from dataclasses import dataclass, replace
from datetime import date

from cyber_worker.engine import cite, evidence, freshness
from cyber_worker.engine.attribution import Claim, excerpt, sentences, steady
from cyber_worker.engine.cite import MARK, NOT_FOUND, URL, Source, Sources
from cyber_worker.engine.evidence import Fact
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message
from cyber_worker.engine.voice import arithmetic, table_total

SECONDS = 40.0     # 最多等模型多久（连排队一起算）
MOVED = "这个数在来源里讲的是「{}」，不是它"
DOUBTS_MAX = 12    # 一次最多改几句，再多的直接注明
SOURCES_MAX = 4    # 每句附几个来源的原文
LISTED = 3         # 末尾那句最多点名几处
SNIP = 18          # 每处引多少字
UNVERIFIED = "没查到出处，要紧的再核对一下。"

# 叫人急救、就医的话任何时候都不改、不加注。120 要像在说急救电话才算：「贷 120 万」「120㎡」照样核对
_URGENT = re.compile(r"(?:拨|叫|呼|打(?![折车包卡])|直接|立刻|立即|马上|赶紧|联系|电话)[^，。；\n]{0,8}?"
                     r"(?<![\d.,])120(?![\d.,]*\s*[\d万千百元块分平㎡天年个位名人克毫度]|\s*(?:ml|g|km)\b)"
                     r"|急诊|急救|(?:马上|立刻|立即|尽快|赶紧|及时)[^，。；\n]{0,6}(?:医院|就医|看医生)|危险信号")
# 说用户自己的伴侣、孩子；带条件的（「要是有孩子」）不算断言
_KIN = re.compile(r"你(?:的|家)?(男朋友|女朋友|男友|女友|老公|老婆|丈夫|妻子|孩子|儿子|女儿)")
_SUPPOSED = re.compile(r"如果|要是|假如|的话|有没有")
_TOTAL = re.compile(r"[\s|*#>\-•]*[^，。：:|\d]{0,8}(?:合计|总计|总共|一共|共计)")
_ITEM_ROW = re.compile(r"^\s*(?:\||[-•*]\s|\d+[.、)]).*\d", re.M)
# 「差 63 分」「超出 210 分」：两个数相减得来的
_DIFF = re.compile(r"((?:还?差|还?剩下?|余下|富余"
                   r"|超出|超过|超|高出|高|低|多出|多|少)了?(?:领|拿|花|出|付|交|赚|省)?\s*(?:约|大约)?\s*)"
                   r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)")
_FAR = 100  # 差有这么大，两个数写在回答别处（前面的表格里）也认；再小的凑巧对上的太多
_COMING = re.compile(r"下一?[集期话回]|预计|下次")
_WEEKLY = re.compile(r"每(?:周|星期)([一二三四五六日天](?:[、和及]?[一二三四五六日天])*)")
_DAY = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
_EPISODE = re.compile(r"第\s*(\d+)\s*[集期话回]")
_NUM = re.compile(r"\d+(?:[.,]\d+)*")
# 行程、计划里排的钟点：是助手自己定的，不用出处；「6:30 开门」是事实，照样核对
_CLOCK = r"\d{1,2}[:：]\d{2}"
_SLOT = re.compile(rf"^[\s|*\-•]*{_CLOCK}(?:\s*(?:[-–—~～]|到|至)\s*{_CLOCK})?(?=[\s|*：:，,])"
                   r"(?!\s*(?:开|关|闭|营业|发车|停|结束|首班|末班))")

ASK = """下面几句话出自一份写给用户的回答，每句都有一处没有依据。照附的来源原文把每句改对，别的字尽量不动。
- 原文里有对的说法：照原文写，句子后面标上那个来源的编号，像 [3]。
- 原文里都没有：去掉没依据的那部分，剩下的照留；整句都没依据，new 写空的。
- 不加原文里没有的数、名字、排名。提醒风险的话要留着。表格的一行还写成同样多格的一行。
只回一个 JSON 对象：{{"fixes": [{{"i": 1, "new": "改好的整句"}}]}}
{said}
{items}"""


@dataclass(frozen=True)
class Doubt:
    claim: Claim
    why: str


@dataclass(frozen=True)
class Outcome:
    answer: str
    fixed: int = 0
    noted: int = 0


def doubts(answer: str, sources: Sources, said: str = "", unread: Collection[str] = (),
           facts: Sequence[Fact] = ()) -> list[Doubt]:
    """没有依据的句子，每句只记一个原因。unread：这次读到的内容里都没有的数。"""
    places = cite.unmarked_places(answer, said)
    out: list[Doubt] = []
    today = date.today()
    own = {n.replace(",", "") for n in _NUM.findall(said)}  # 用户说的、计算工具算出来的数
    worked = [float(n) for n in own if re.fullmatch(r"\d+(?:\.\d+)?", n)]
    about = evidence.subject(said, facts)
    for c, heading in sentences(answer):
        whole, c = c, replace(c, text=_without_known_links(c.text, sources, said))
        if _URGENT.search(c.text):
            continue
        other = evidence.misplaced(c.text, _name(c.topic), c.nums, facts, about)
        if heading:  # 小标题里写着数的，也看是不是安错了对象
            if other and about:
                out.append(Doubt(whole, MOVED.format(other)))
            continue
        said_there = _without_worked_out(c, _SLOT.sub("", c.text), said, answer)
        gone = [n for n in c.nums if (s := sources.get(n)) and s.gone]
        unknown = [n for n in c.nums if sources.get(n) is None]
        why = ""
        if kin := assumed_kin(c.text, said):
            why = f"用户没说过自己有{kin}：去掉或换成不提这个人的说法，别的照留"
        elif unknown:
            why = "标的来源不存在"
        elif gone:
            why = f"[{gone[0]}] 那一页已经打不开了，不能当依据"
        elif ranks := cite.ranks_in(c.text, c.nums, sources, said):
            why = f"「{ranks[0]}」来源里没写"
        elif c.nums and (missing := cite.missing_figures(said_there, c.nums, sources, said)):
            why = f"{'、'.join(missing)} 在标的来源里找不到"
        elif other and (c.nums or about):
            why = MOVED.format(other)
        elif sources.items and (sure := cite.promised(c.text, said)):
            why = f"「{sure}」是打包票：只写来源里查到的情况和差多少，没查到依据的那几样写明没查到，别说一定行"
        elif not c.nums and sources.items and not NOT_FOUND.search(c.text) and (rates := cite.compared_rates(c.text)):
            why = f"「{rates}」没有来源：原文里有这个比较才留，方向照原文写"
        elif pair := cite.unproved_alias(c.text, sources):
            why = f"来源里「{pair[0]}」和「{pair[1]}」是分开写的，没说是同一样：照原文分开写"
        elif c.nums and all(freshness.passed_off_as_now(c.text, s.published if s else None, today, bool(s and s.volatile))
                            for s in map(sources.get, c.nums)):
            day = max(s.published for n in c.nums if (s := sources.get(n)) and s.published)
            why = f"来源是 {day.year} 年 {day.month} 月的，不能写成现在的：写明是那时候的数"
        elif not NOT_FOUND.search(c.text) and not _summed(c, answer):
            worked_out = _next_airing(c.text, answer, today)
            if lone := [n for n in _NUM.findall(said_there) if n in unread and n not in worked_out
                        and n.replace(",", "") not in own and not cite.rounded_from(n, worked)]:
                why = f"{'、'.join(lone)} 没有读到过"
            elif named := [p for p in places if p in c.text]:
                why = f"「{named[0]}」没标出处"
                places = [p for p in places if p not in named]
        if why:
            out.append(Doubt(whole, why))
    return out


def _still_used(old: str, new: str, rest: str) -> bool:
    """只删不换的改法，删掉的数回答别处还在用：删了后面的计算、结论就没了来由，留着原句注明。"""
    before, after = set(_FIGURE.findall(cite.strip(old))), set(_FIGURE.findall(cite.strip(new)))
    gone = {n for n in before - after if len(re.sub(r"\D", "", n)) >= 2}
    return bool(gone) and not after - before and any(re.search(rf"(?<![\d.,]){re.escape(n)}(?![\d]|[.,]\d)", rest) for n in gone)


def _without_known_links(text: str, sources: Sources, said: str) -> str:
    """查到过的网址去掉再核对：里面的编号不是说法，不用出处。没见过的网址留着照查。"""
    def known(m: re.Match[str]) -> str:
        url = m[0].rstrip("/?.,;:!")
        return "" if url in said or any(url in s.url or url in s.text for s in sources.items) else m[0]
    return re.sub(URL, known, text)


def _next_airing(text: str, answer: str, today: date) -> set[str]:
    """「下一集预计几月几日」里照每周几更新推出来的数：星期对得上、就在后面两周内，集数是现在的加一。推对了不算没依据。"""
    if not _COMING.search(text):
        return set()
    weekly = {d for run in _WEEKLY.findall(answer) for d in run.replace("天", "日")}
    out: set[str] = set()
    for m in _DAY.finditer(text):
        try:
            day = date(today.year, int(m[1]), int(m[2]))
            day = day if day >= today else day.replace(year=today.year + 1)
        except ValueError:
            continue
        if (day - today).days <= 14 and "一二三四五六日"[day.weekday()] in weekly:
            out |= {m[1], m[2]}
    nums = set(_EPISODE.findall(answer))
    return out | {n for n in _EPISODE.findall(text) if str(int(n) - 1) in nums}


# 同一种量的几个单位，换成最小的那个
_UNITS = {"mm": 1, "毫米": 1, "cm": 10, "厘米": 10, "公分": 10, "dm": 100, "m": 1000, "米": 1000, "km": 1e6, "公里": 1e6,
          "g": 1, "克": 1, "斤": 500, "kg": 1000, "公斤": 1000, "千克": 1000, "ml": 1, "毫升": 1, "l": 1000, "升": 1000}
_KINDS = ({"mm", "毫米", "cm", "厘米", "公分", "dm", "m", "米", "km", "公里"}, {"g", "克", "斤", "kg", "公斤", "千克"},
          {"ml", "毫升", "l", "升"})
_SIZED = re.compile(rf"(\d+(?:\.\d+)?)\s*({'|'.join(sorted(_UNITS, key=len, reverse=True))})(?![a-z])", re.I)


def _across_units(num: str, claim: Claim, text: str) -> bool:
    """「80cm 的位置，机身 668mm，还剩 13cm」：两个数的单位不一样，换成一样再减。取整差不到一个单位算对。"""
    own = next((m for m in _SIZED.finditer(claim.text) if m[1] == num), None)
    if own is None:
        return False
    unit = own[2].lower()
    kind = next(k for k in _KINDS if unit in k)
    sizes = {float(m[1]) * _UNITS[m[2].lower()] for m in _SIZED.finditer(text) if m[2].lower() in kind}
    want, near = float(num) * _UNITS[unit], 10.0 ** -len(num.partition(".")[2]) * _UNITS[unit]
    return any(abs(a - b - want) < near for a in sizes for b in sizes if a > b)


def _subtracted(num: str, claim: Claim, said: str, answer: str) -> bool:
    """这个数是不是这句（连前一句）里或用户说的某两个数的差：自己算的，没有出处可查。大一点的差，回答里别处的两个数也算。"""
    want = float(num.replace(",", ""))
    text = f"{claim.before} {_DIFF.sub('', claim.text)} {said} {_DIFF.sub('', answer) if want >= _FAR else ''}"
    known = {float(x.replace(",", "")) for x in _NUM.findall(text) if re.fullmatch(r"[\d,]+(?:\.\d+)?", x)}
    if want > 0 and _across_units(num, claim, f"{text} {_DIFF.sub('', answer)}"):
        return True
    off = cite.rounding(num) / 2 if want >= _FAR else 0  # 差 373 写成「多约 370」
    return want > 0 and any(abs(a - b - want) <= max(off, 0.005) for a in known for b in known)


def _without_worked_out(claim: Claim, text: str, said: str, answer: str) -> str:
    """自己算出来的数去掉再查出处：两个数的差、句子里写着算式又算对了的结果。"""
    text = _DIFF.sub(lambda m: m[1] if _subtracted(m[2], claim, said, answer) else m[0], text)
    text = _without_multiples(claim, text, said, answer)
    return arithmetic.without_right_results(text)


_ROUND_TRIP = re.compile(r"(?:往返|来回)[^\d，。；\n]{0,6}(\d+(?:\.\d+)?)(?![\d.:：])")
_TIMES = re.compile(r"[×xX*]\s*(\d{1,2})(?!\d)|(?<!\d)(\d{1,2})\s*(?:个)?(?:人|晚|天|间|份|张)")


def _without_multiples(claim: Claim, text: str, said: str, answer: str) -> str:
    """往返价是单程的两倍、表格里「单价 | ×3 人」这样乘出来的：是算出来的，单程价、单价自己另外核对。"""
    rest = answer[:claim.start] + answer[claim.end:]
    known = {float(x) for x in _NUM.findall(rest + said) if re.fullmatch(r"\d+(?:\.\d+)?", x)}
    trips = {m[1] for m in _ROUND_TRIP.finditer(text) if float(m[1]) / 2 in known}
    text = _ROUND_TRIP.sub(lambda m: m[0][:m.start(1) - m.start()] if m[1] in trips else m[0], text)
    if "|" not in claim.raw:
        return text
    before = answer[:claim.start].rstrip("\n").split("\n")
    table = list(itertools.takewhile(lambda ln: "|" in ln, reversed(before)))
    times = {float(a or b) for a, b in _TIMES.findall(table[-1])} if table else set()
    cells = claim.text.split("|")
    amounts = [float(m[1]) if (m := re.fullmatch(r"[\s*约≈¥￥]*(\d+(?:\.\d+)?)\s*(?:元|块)?[\s*]*", c)) else None for c in cells]
    made = {f"{b:g}" for a, b in itertools.combinations([x for x in amounts if x], 2) if any(a * k == b for k in times)}
    return re.sub(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])", lambda m: "" if m[0] in made else m[0], text) if made else text


def _recite(answer: str, sources: Sources, said: str) -> str:
    """数是对的、只是编号标错了：换成真写着这个数的那个来源。那几句相关原文里得有全部的数，不靠碰巧。"""
    for c, heading in reversed(sentences(answer)):
        if heading or not c.nums or not any(len(x) >= 3 for x in _NUM.findall(c.text)):
            continue
        if any(sources.get(n) is None for n in c.nums) or not cite.missing_figures(c.text, c.nums, sources, said):
            continue
        right = [s.n for s in sources.items if s.n not in c.nums and not s.gone
                 and not cite.missing_figures(c.text, (1,), Sources([Source(1, "", "", excerpt(c, s.text))]), said)]
        if len(right) == 1:
            answer = answer[:c.start] + _append(MARK.sub("", c.raw).rstrip(), f"[{right[0]}]") + answer[c.end:]
    return answer


def _to_copy(answer: str, claim: Claim) -> bool:
    """写在引用块里、给用户照着发出去的话：里面不能插注。"""
    return answer[answer.rfind("\n", 0, claim.start) + 1:].lstrip().startswith(">")


def _summed(claim: Claim, answer: str) -> bool:
    """这句是前面几行明细的合计：自己加出来的，没有出处可查。"""
    return bool(_TOTAL.match(claim.text)) and len(_ITEM_ROW.findall(answer[:claim.start])) >= 2


def assumed_kin(text: str, said: str) -> str:
    """句子里说到用户的伴侣、孩子，用户却没提过：返回那个称呼，没有是空的。"""
    hit = _KIN.search(text)
    return hit[1] if hit and hit[1] not in said and not _SUPPOSED.search(text) else ""


def _name(topic: str) -> str:
    """小标题里的名字：去掉序号、括号里的说明。"""
    return re.sub(r"^\s*(?:\d+|[一二三四五六七八九十]+)[.、)）]\s*|[（(].*?[)）]", "", topic).strip()


def repair(llm: LLM | None, answer: str, sources: Sources, said: str = "", unread: Collection[str] = (),
           facts: Sequence[Fact] = (), seconds: float = SECONDS) -> Outcome:
    """把没有依据的句子改对；llm 为 None 时只注明，不改。"""
    answer = _recite(answer, sources, said)
    found = doubts(answer, sources, said, unread, facts)
    if not found:
        return Outcome(answer)
    new = _ask(llm, found[:DOUBTS_MAX], sources, said, seconds) if llm is not None else {}
    fixed, before = 0, answer
    left: list[Doubt] = []  # 没改成、要在末尾说一声的
    for i, d in reversed(list(enumerate(found, 1))):
        c = d.claim
        text = new.get(i)
        good = text is not None and _sound(c, text, sources, said, unread, facts) \
            and not _still_used(c.raw, text, answer[:c.start] + answer[c.end:])
        fixed += good
        kept = c.raw
        if not good and not assumed_kin(c.text, said) and not _to_copy(answer, c):
            note = _dated(d.why)
            kept = _noted(c, sources, note)
            if not note:
                left.insert(0, d)
        answer = answer[:c.start] + (text if good and text is not None else kept) + answer[c.end:]
    answer = _tidy(table_total.carry(before, answer), before)
    return Outcome(answer + _footnote(left), fixed, len(found) - fixed)


def _ask(llm: LLM, found: list[Doubt], sources: Sources, said: str, seconds: float) -> dict[int, str]:
    items = []
    for i, d in enumerate(found, 1):
        ranked = sorted((s for s in sources.items if not s.gone and s.n not in d.claim.nums),
                        key=lambda s: -len(set(excerpt(d.claim, s.text, 2)) & set(d.claim.text)))
        cited = [s for n in d.claim.nums if (s := sources.get(n)) and not s.gone]
        seen = "\n".join(f"  来源 [{s.n}]：{text}" for s in [*cited, *ranked][:SOURCES_MAX] if (text := excerpt(d.claim, s.text)))
        items.append(f"第 {i} 句{f'（在「{d.claim.topic}」下面）' if d.claim.topic else ''}：{d.claim.raw}\n"
                     f"  哪里不对：{d.why}\n{seen or '  （没有相关的来源）'}")
    ask = ASK.format(said=f"用户自己说的（不用出处）：{said}" if said else "", items="\n\n".join(items))
    pool = ThreadPoolExecutor(1, thread_name_prefix="touch-up")
    try:
        raw = pool.submit(ask_json, llm, [Message("user", ask)], retries=0, temperature=0, think=False,
                          max_seconds=seconds).result(seconds)
    except (Late, LLMTooLong, LLMUnavailable, LLMError):
        return {}
    finally:
        pool.shutdown(wait=False)
    return {x["i"]: x["new"].strip() for x in (raw or {}).get("fixes") or []
            if isinstance(x, dict) and isinstance(x.get("i"), int) and isinstance(x.get("new"), str)}


def _sound(claim: Claim, new: str, sources: Sources, said: str, unread: Collection[str],
           facts: Sequence[Fact]) -> bool:
    """改法能不能用：没多出没依据的东西，提醒风险的话还在，排版没坏。"""
    if "\n" in new or new.count("|") != claim.raw.count("|") or new.count("**") % 2 != claim.raw.count("**") % 2:
        return not new and "|" not in claim.raw and claim.raw.count("**") % 2 == 0 and steady(claim.text, "")
    if any(url not in new for url in re.findall(URL, claim.raw) if not _without_known_links(url, sources, said)):
        return False  # 查到过的链接不能删
    if not steady(claim.text, new) or hollowed(cite.strip(claim.raw), cite.strip(new)):
        return False
    if "|" in claim.raw and (_blanked(claim.raw, new) or (_NUM.search(claim.text) and not _NUM.search(cite.strip(new)))):
        return False  # 表格里删出了空格子：留原来的，注明没查到出处
    added = set(_NUM.findall(cite.strip(new))) - set(_NUM.findall(claim.text))
    if added and not MARK.search(new):
        return False
    if evidence.misplaced(new, _name(claim.topic), cite.marks(new), facts, evidence.subject(said, facts)):
        return False
    return not doubts(new, sources, said, unread)


_FIGURE = re.compile(r"\d+(?:[.,:：]\d+)*(?:\s*(?:[-–—~～]|到|至)\s*\d+(?:[.,:：]\d+)*)?\s*[%％万亿]?")
_EDGE = 2  # 数的左右各看几个字


def hollowed(old: str, new: str) -> bool:
    """只把数抠掉、两边的字原样留着（「每月多约 元」「烧到以上再吃」）：句子残了，不能用。"""
    bare_old, bare_new = re.sub(r"[ \t*]", "", old), re.sub(r"[ \t*]", "", new)
    if re.search(r"[（(「\[][，、,\s]*[）)」\]]", bare_new) and not re.search(r"[（(「\[][，、,\s]*[）)」\]]", bare_old):
        return True
    for m in _FIGURE.finditer(bare_old):
        left, right = bare_old[max(0, m.start() - _EDGE):m.start()], bare_old[m.end():m.end() + _EDGE]
        # 「3.2 万」只剩「万」也算
        units = [right, bare_old[m.end() - 1:m.end() + _EDGE - 1]] if m[0][-1:] in "%％万亿" else [right]
        for unit in units:
            if not unit or not re.match(r"[\w%％℃°/]", unit):
                continue  # 数后面就是标点：去掉它，前半句还读得通
            joint = left + unit
            if (joint in bare_new and joint not in bare_old) if left else bare_new.startswith(unit):
                return True
    return False


_EMPTY_CELL = " *—–-/"  # 只剩这些的格子等于空着


def _blanked(old: str, new: str) -> bool:
    """表格的一行改完以后，有原来写着东西的格子空了。"""
    pairs = zip(old.strip().strip("|").split("|"), new.strip().strip("|").split("|"), strict=False)
    return any(cite.strip(a).strip(_EMPTY_CELL) and not cite.strip(b).strip(_EMPTY_CELL) for a, b in pairs)


def _dated(why: str) -> str:
    """来源旧了的，句子后面写明是哪年哪月的数；别的不在正文里注。"""
    old = re.match(r"来源是 (\d+ 年 \d+ 月)的", why)
    return f"（这是 {old[1]}的数，现在可能变了）" if old else ""


def _noted(claim: Claim, sources: Sources, note: str = "") -> str:
    """改不了的原句：不存在、打不开的编号去掉；来源旧了的注明是什么时候的。"""
    good = {n for n in claim.nums if (s := sources.get(n)) and not s.gone}
    text = MARK.sub(lambda m: m[0] if int(m[1]) in good else "", claim.raw).rstrip()
    return _append(text, note)


def _snippet(claim: Claim, why: str = "") -> str:
    """末尾点名时引的几个字：表格一行取没查到的数在的那格，长句取那个数在的那小句。"""
    parts = [p.strip(" *※-") for p in re.split(r"\||[，。；\n]|[：:](?!\d)|(?<!\d)[：:]", cite.strip(claim.text))]
    parts = [p for p in parts if p]
    missing = _NUM.findall(why)
    best = next((p for p in parts if any(re.search(rf"(?<![\d.]){re.escape(n)}(?![\d.])", p) for n in missing)),
                next((p for p in parts if _NUM.search(p)), parts[0] if parts else ""))
    head = parts[0] if "|" in claim.raw and parts and parts[0] != best else ""
    text = re.sub(r"\*{2}", "", f"{head} {best}").strip()
    return text if len(text) <= SNIP else text[:SNIP] + "…"


def _footnote(left: list[Doubt]) -> str:
    """没改成的几处合成一两句，放在回答最后：没查到出处的、来源里讲的是别人的。"""
    out = []
    moved = {x: m[1] for d in left if (m := re.fullmatch(MOVED.format("(.+)"), d.why)) and (x := _snippet(d.claim, d.why))}
    out += [f"「{x}」来源里讲的是「{who}」，不一定适用。" for x, who in list(moved.items())[:LISTED]]
    names = list(dict.fromkeys(x for d in left if (x := _snippet(d.claim, d.why)) and x not in moved))
    if names:
        more = f"等 {len(names)} 处" if len(names) > LISTED else ""
        out.append(f"「{'」「'.join(names[:LISTED])}」{more}{UNVERIFIED}")
    return "\n\n" + "".join(out) if out else ""


def _append(text: str, note: str) -> str:
    """加在句子末尾、标点和表格竖线的前面。"""
    end = re.search(r"\s*\|$|[。！？!?；;]*(?:\s*\[\d{1,2}\])*$", text)
    at = end.start() if end else len(text)
    return text[:at] + note + text[at:]


_LEADS_IN = re.compile(r"[：:]\s*\**\s*$|以下|下面|如下|这几[个家条样]")
_LISTED_LINE = re.compile(r"\s*(?:[-*•>]\s|\d+[.、)）]|\|)")


def _tidy(answer: str, before: str = "") -> str:
    """整句去掉以后剩下的空列表项去掉；引出一串东西的那行，后面的都没了也一起去掉。"""
    lines = [ln for ln in answer.split("\n") if not re.fullmatch(r"\s*(?:[-*•>]|\d+[.、)）])\s*", ln)]
    led = _lead_ins(before.split("\n"))
    if gone := led - _lead_ins(lines):
        lines = [ln for ln in lines if ln not in gone]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _lead_ins(lines: list[str]) -> set[str]:
    """后面紧跟着一串列表、表格的引出句。"""
    full = [ln for ln in lines if ln.strip()]
    return {a for a, b in itertools.pairwise(full)
            if _LEADS_IN.search(a) and not _LISTED_LINE.match(a) and not a.lstrip().startswith("#") and _LISTED_LINE.match(b)}
