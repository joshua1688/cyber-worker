"""回答带出处（citations / grounding）：上网查到的网页编号成来源，回答里每个说法后面写 [n]；
程序把编号收掉、列出用到的来源，并核对说法里的数是不是真在标的那个来源里。"""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from cyber_worker.engine.voice.figures import same_clock

MARK = re.compile(r"\s*[\[【［](\d{1,2})[\]】］]")  # 回答里的出处编号：[1] 【2】 ［3］
_LEAD = re.compile(r"(?:\s*[\[【［]\d{1,2}[\]】］])+")  # 一段开头的编号
URL = r"https?://[^\s\[\]【】［］（）()「」<>|，。；！？]+"
_SENT = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]*")  # 一句：到句末标点或换行为止
_NUM = re.compile(r"\d+(?:[.:：,]\d+)*")
NOT_FOUND = re.compile(r"没查到|查不到|没找到|找不到|没有.{0,6}(?:信息|资料|结果)")


@dataclass
class Source:
    n: int
    title: str
    url: str
    text: str = ""  # 读到的内容（搜索结果是标题 + 摘要，读过的网页是正文）
    published: date | None = None  # 哪天发的，认不出是 None
    volatile: bool = False  # 查会变的事（价格、现任、版本）时搜到的：旧来源里的说法不能当现在的
    opened: bool = False  # 读过那一页的正文，不只是搜索摘要
    shown: str = ""  # 这一页交给模型看过的段落：再读一次时不重复给
    gone: bool = False  # 打开过，那一页打不开（不存在了）：只剩搜索摘要，不能当依据

    @property
    def site(self) -> str:
        return re.sub(r"^www\.", "", urllib.parse.urlparse(self.url).hostname or "")


@dataclass
class Sources:
    """这件事里查到的来源，按先后编号；同一个网址只编一个号（读了全文就换成全文）。"""
    items: list[Source] = field(default_factory=list)
    days: str = ""  # 照放假通知算好、已经给过模型的那份日子表

    def add(self, title: str, url: str, text: str, published: date | None = None,
            volatile: bool = False) -> int:
        for s in self.items:
            if s.url == url:
                if len(text) > len(s.text):
                    s.text, s.title = text, title or s.title
                s.published = published or s.published
                s.volatile = s.volatile or volatile
                return s.n
        self.items.append(Source(len(self.items) + 1, title, url, text, published, volatile))
        return len(self.items)

    def lost(self, url: str) -> None:
        """这个网址打开过、那一页不在了。"""
        for s in self.items:
            s.gone = s.gone or s.url == url

    def get(self, n: int) -> Source | None:
        return self.items[n - 1] if 1 <= n <= len(self.items) else None


def marks(text: str) -> tuple[int, ...]:
    """这段话标的出处编号。"""
    return tuple(dict.fromkeys(int(x) for x in MARK.findall(text)))


def strip(answer: str) -> str:
    """去掉出处编号（页面上收进「N 个来源」里）。"""
    return MARK.sub("", answer)


_ONLY_MARKS = re.compile(r"(?m)([：:]|(?<=[^\n])\|)[ \t]*((?:[\[【［]\d{1,2}[\]】］][ \t、,，]*)+)(?=\||[ \t]*$)")


# 拿编号当名字用的：「按 [8] 的公式」「来自 [8]（科普文）」「，[4] 里也写了」；「用手接着按[8]。」只是编号
_AS_NOUN = re.compile(r"((?:按照|(?<![着续力住直再别先轻重长点])按(?=[ \t]*(?:\[\d{1,2}\])+[ \t]*[^\s。！？；])"
                      r"|参照|参见|(?<![何律有无没么学实])(?:根据|依据)|来自|出自"
                      r"|(?<![数证论收票根依])据|(?<![意常可少罕看])见)[ \t]*"
                      r"|[，,：:（(、和][ \t]*(?=(?:\[\d{1,2}\])+[ \t]*(?:的|里|中|上|也|都|只|还|没|写|说|（)))"
                      r"((?:\[\d{1,2}\])+)")
NOUN_SHOWN = 20  # 写进句子里的来源名最多几个字


def _short_title(s: Source) -> str:
    """网页标题去掉后面一串站名、栏目（「正题|频道|地名_某某网」）：竖线留着还会把表格撑破。"""
    parts = [p.strip() for p in re.split(r"[|｜_]|\s[-–—]\s", s.title) if p.strip()]
    return parts[0] if parts else s.site


def name_sources(answer: str, sources: Sources) -> str:
    """「某某标准：[3]」、表格里只写了编号的格子：补上来源的名字，去掉编号以后不会剩半句、空一格。"""
    def named(m: re.Match) -> str:
        got = [s for n in marks(m[2]) if (s := sources.get(n))]
        titles = "、".join(dict.fromkeys(_short_title(s)[:TITLE_SHOWN] for s in got))
        gap = " " if m[1] == "|" else ""
        return f"{m[1]}{gap}{titles}{m[2].rstrip()}{gap}" if titles else m[0]
    def noun(m: re.Match) -> str:
        first = next((s for n in marks(m[2]) if (s := sources.get(n))), None)
        name = _short_title(first)[:NOUN_SHOWN] if first else ""
        return f"{m[1].rstrip()}「{name}」{m[2]}" if name else m[0]
    return _AS_NOUN.sub(noun, _ONLY_MARKS.sub(named, answer))


TITLE_SHOWN = 40


def claims(answer: str) -> list[tuple[str, tuple[int, ...]]]:
    """回答拆成一句句：（去掉编号的句子, 这句标的编号）。编号写在句号后面的也算这一句的。"""
    out: list[tuple[str, tuple[int, ...]]] = []
    for m in _SENT.finditer(answer):
        seg = m.group(0)
        lead = _LEAD.match(seg)
        if lead and out:  # 「……。[2]下一句」：句号后面紧跟的编号是前一句的
            prev, had = out[-1]
            out[-1] = (prev, tuple(dict.fromkeys((*had, *(int(x) for x in MARK.findall(lead.group(0)))))))
            seg = seg[lead.end():]
        nums = tuple(int(x) for x in MARK.findall(seg))
        if text := strip(seg).strip():
            out.append((text, nums))
    return out


_PLACE = re.compile(r"[\u4e00-\u9fff]{2,16}?(?:医院|卫生院|月子中心|"
                    r"门诊部|口腔|诊所|学院|大学|中学|小学|幼儿园|公司|律所|事务所)")
_GENERIC = re.compile(r"(?:三甲|综合|专科|公立|私立|民办|公办|普通|正规|大|小|好|这|那|哪|家|去|到|的|在|当地|本地|附近|社区|"
                      r"重点|了|所|个|以后|考|上|读|你)(?:医院|卫生院|月子中心|"
                      r"门诊部|口腔|诊所|学院|大学|中学|小学|幼儿园|公司|律所|事务所)$")


_RANK = re.compile(r"公认|最强|最好的|顶尖|数一数二|第一梯队|"
                   r"(?:全国|全省|省内|全市|当地|本地|排名|排)?(?:第一|第二|第三|前[一二三四五十两\d]+)(?:名|位|强)?"
                   r"(?![天步条个种次年月周段节章季日层届批遍道下人医中附小院])")


def ranks_in(text: str, nums: tuple[int, ...], sources: Sources, said: str = "") -> list[str]:
    """这一句里说谁名气大、排第几，标的来源里却没有这几个字（或者没标来源）的地方。用户自己说的、写明没查到的不算。"""
    known = said + "".join(s.text for n in nums if (s := sources.get(n)))
    out = []
    for m in _RANK.finditer(text):
        clause = re.split(r"[，,]|但", text[:m.start()])[-1]
        about = _PLACE.search(text) or "强" in m[0] or "公认" in m[0] or re.search(r"实力|水平|口碑", clause)
        if about and m[0] not in known and not NOT_FOUND.search(clause):
            out.append(text[max(0, m.start() - 10):m.end() + 6].strip("*，、 "))
    return out


def unbacked_ranks(answer: str, sources: Sources, said: str = "") -> list[str]:
    """整份回答里没有依据的排名、名气的话。"""
    return list(dict.fromkeys(x for text, nums in claims(answer) if not text.lstrip().startswith("#")
                              for x in ranks_in(text, nums, sources, said)))


# 替用户打包票的话
_PROMISE = re.compile(r"稳(?:上|进|过|赚|拿)|包(?:过|上|赚|治)|肯定(?:能|可以|会)|"
                      r"一定(?:能|可以|会)|百分之?百(?:能|会)?|闭(?:着)?眼(?:上|选|买)|万无一失")
_DENIED = re.compile(r"(?:不|没|别|未必|并非|谁说|不敢说)[^，。；\n]{0,4}$")
# 拿比率、机会比高低：自己加减不出来，得有人统计过
_RATES = re.compile(r"[^，。；！？|\n]{0,12}(?:率|概率|几率|机会|比例|风险|难度)[^，。；！？|\n]{0,8}(?:比|高于|低于|大于|小于)"
                    r"[^，。；！？|\n]{0,14}(?:高|低|大|小|多|少|强|差|率)")


def promised(text: str, said: str = "") -> str:
    """打了包票的那几个字；用户自己这么问的、说「不一定能」的不算。"""
    return next((m[0] for m in _PROMISE.finditer(text) if m[0] not in said and not _DENIED.search(text[:m.start()])), "")


def compared_rates(text: str) -> str:
    """说哪边的比率、机会更高更低的那半句；没有是空的。"""
    m = _RATES.search(text)
    return m[0].strip("*，、 ") if m else ""


_ALIAS = re.compile(r"([\u4e00-\u9fff]{2,8})\s*[（(]\s*([A-Za-z][A-Za-z0-9 .\-]{3,30}?)\s*[）)]")
_BESIDE = 6  # 原文里两个名字离得这么近，才算说的是同一样


def unproved_alias(text: str, sources: Sources) -> tuple[str, str] | None:
    """「甲（Yyy）」把两个名字写成同一样东西，可来源里两个都有、却从没挨着写过：多半是把并列的两样合成了一样。"""
    for m in _ALIAS.finditer(text):
        name, other = m[1], m[2]
        texts = [s.text for s in sources.items]
        # 名字前面可能连着别的字（「含有虾青素」）：来源里有的最长的那截才是名字
        name = next((name[i:] for i in range(len(name) - 1) if any(name[i:] in t for t in texts)), "")
        if not name or not any(other.lower() in t.lower() for t in texts):
            continue
        near = re.compile(rf"{re.escape(name)}[^，,、；;。\n]{{0,{_BESIDE}}}{re.escape(other)}|"
                          rf"{re.escape(other)}[^，,、；;。\n]{{0,{_BESIDE}}}{re.escape(name)}", re.I)
        if not any(near.search(t) for t in texts):
            return name, other
    return None


def _value(figure: str) -> float | None:
    """一个数的大小；时间这类不是数的返回 None。"""
    try:
        return float(figure.replace(",", ""))
    except ValueError:
        return None


_AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*([万亿])(\d)?(?![\d.])")
_SIZE = {"万": 10 ** 4, "亿": 10 ** 8}


def _amounts(text: str) -> list[tuple[str, float]]:
    """带「万、亿」的数和它的大小：1.5 万、1万5 都是 15000。"""
    return [(m[1], round((float(m[1]) + int(m[3] or 0) / 10) * _SIZE[m[2]], 2)) for m in _AMOUNT.finditer(text)]


def rounding(figure: str) -> float:
    """这个数约到了哪一位：2700 约到百位（100），373 没约（0）。三位以下的不算约过。"""
    digits = figure.replace(",", "")
    zeros = len(digits) - len(digits.rstrip("0"))
    return 10 ** zeros if digits.isdigit() and len(digits) >= 3 and 0 < zeros < len(digits) else 0


def rounded_from(figure: str, known: Iterable[float]) -> bool:
    """「约 2700」是不是从手上的 2687 约出来的。"""
    step = rounding(figure)
    return bool(step) and any(k and abs(k - float(figure.replace(",", ""))) <= step / 2 for k in known)


_LENGTHS = {"mm": 1.0, "毫米": 1.0, "cm": 10.0, "厘米": 10.0, "公分": 10.0, "m": 1000.0, "米": 1000.0}
_WEIGHTS = {"g": 1.0, "克": 1.0, "斤": 500.0, "kg": 1000.0, "公斤": 1000.0, "千克": 1000.0}


def _other_unit(figure: str, text: str, seen: str) -> bool:
    """回答写 79.2cm、来源写 792mm：是同一个数。来源没写单位的（参数表里的 792×600）只按毫米认。"""
    for units in (_LENGTHS, _WEIGHTS):
        names = "|".join(sorted(units, key=len, reverse=True))
        own = re.search(rf"(?<![\d.]){re.escape(figure)}\s*({names})(?![a-z])", text, re.I)
        if own is None:
            continue
        size = float(figure.replace(",", "")) * units[own[1].lower()]
        sized = re.finditer(rf"(\d+(?:\.\d+)?)\s*({names})(?![a-z])", seen, re.I)
        there = {round(float(m[1]) * units[m[2].lower()], 3) for m in sized}
        if units is _LENGTHS:
            there |= {float(x) for x in re.findall(r"(?<![\d.])\d{3,4}(?=\s*[×xX*])|(?<=[×xX*])\s*\d{3,4}(?![\d.])", seen)}
        if round(size, 3) in there:
            return True
    return False


def missing_figures(text: str, nums: tuple[int, ...], sources: Sources, said: str = "") -> list[str]:
    """这一句里的数，标的来源里找不到的。整个数对得上才算（7:00 不算 17:00 里的）；用户自己说的数不算。"""
    own = {x.replace(",", "") for x in _NUM.findall(said)}  # 1307 和 1,307 是同一个数
    seen = "\n".join(s.text for n in nums if (s := sources.get(n))).replace(",", "")
    missing = [x for x in dict.fromkeys(_NUM.findall(text)) if len(x) >= 2 and x.replace(",", "") not in own
               and not re.search(rf"(?<![\d.:]){re.escape(x.replace(',', ''))}(?![\d]|[.:]\d)", seen)]
    if missing:  # 同一个数两种写法：回答写 1.5 万，来源写 15000 或 1万5
        there = {*(v for _, v in _amounts(seen)), *(float(x) for x in re.findall(r"\d+(?:\.\d+)?", seen))}
        said_as = dict(_amounts(text))
        missing = [x for x in missing if said_as.get(x, _value(x)) not in there]
    missing = [x for x in missing if not _other_unit(x, text, seen)]
    worked = [v for x in own if (v := _value(x)) is not None]
    return [x for x in missing if not same_clock(x, text, seen) and not rounded_from(x, worked)]


def uncited(answer: str, sources: Sources) -> str:
    """查过网、整份回答一个出处都没标：返回要模型改的话；说没查到、只是一两句客气话的不用标。"""
    got = claims(answer)
    if not sources.items or any(nums for _, nums in got) or NOT_FOUND.search(answer) \
            or not any(_NUM.search(t) or len(t) > 12 for t, _ in got):
        return ""
    return ("这件事查过网：回答里每个从网上查到的说法，后面写上出处编号（工具结果里的 [1] [2]），"
            "只标真在那个来源里看到的；查不到出处的说法删掉或者照实说没查到")


def unmarked_places(answer: str, said: str = "") -> list[str]:
    """回答里点了名的医院、学校、机构，所在那一段一个出处都没标的；用户自己说的不算。"""
    out: list[str] = []
    topic_marked = False
    for block in re.split(r"\n\s*\n", answer):
        if block.lstrip().startswith("#"):
            topic_marked = False
        marked = bool(MARK.search(block))
        names = [m[0] for m in _PLACE.finditer(block) if not _GENERIC.search(m[0]) and m[0] not in said]
        if names and not marked and not topic_marked and not NOT_FOUND.search(block):
            out += names
        topic_marked = topic_marked or marked
    return list(dict.fromkeys(out))


EXPLAIN = re.compile(r"怎么回事|来龙去脉|前因后果|(?:事情?|事件|新闻|热点|热搜|经过)[^，。；\n]{0,8}[讲说](?:清楚|明白)"
                     r"|[讲说](?:清楚|明白)[^，。；\n]{0,6}(?:这件事|事情|事件|经过|新闻)")  # 用户要的是事情的经过，不只是标题
ONLY_TITLE = re.compile(r"只(?:看|读|查)到(?:了)?.{0,4}(?:标题|题目)|没(?:看|读|查|找)到(?:正文|经过|详细)")  # 照实说了
_FILL_IN = re.compile(r"[（(]写[^）)]*[）)]")  # 「（写买了什么、怎么回事）」是告诉用户该填什么，不是他要的东西
_CLAUSE = re.compile(r"[，,：:；;]")
_STORY = 40   # 一段话至少这么长、又成句，才算正文
_ABOUT = 4    # 正文和说法至少有这么多处（两个字一组）一样，才算讲的是这件事


def _stories(text: str) -> list[str]:
    """来源里成句的正文：够长、有逗号断开、以句号收尾的；问句、榜单、目录里一行行的标题不算。"""
    return [m.group(0) for line in text.splitlines()
            for m in re.finditer(r"[^。！？!?]+[。！!]", line) if len(m.group(0)) >= _STORY and _CLAUSE.search(m.group(0))]


_LIST_LINES = 6  # 至少这么多行、一句成段的正文都没有，才算只有标题的榜单
TITLES_ONLY = ("这一页只有标题，没有经过，而用户要讲清楚是怎么回事：先别交差，也别照标题猜。按用户要的条数挑，再多挑两条备着"
               "（几个标题说的是同一件事只算一条），关键词写进同一次 web_search 的 queries 一起搜；"
               "搜不到经过的那条，换成备着的、讲得清的")


def titles_note(task: str, page: str) -> str:
    """用户要讲清楚经过，读到的这一页却只是一张标题榜：当场提醒去搜，不等写完了再退回。"""
    lines = [x for x in page.splitlines() if x.strip()]
    if len(lines) < _LIST_LINES or _stories(page) or not EXPLAIN.search(_FILL_IN.sub("", task)):
        return ""
    return TITLES_ONLY


def headlines_only(task: str, answer: str, sources: Sources) -> list[str]:
    """用户要讲清楚经过，回答里哪几条标的来源只有标题、没有讲这件事的正文：返回这几条的开头。"""
    if not EXPLAIN.search(_FILL_IN.sub("", task)):
        return []
    pairs = lambda t: {t[i:i + 2] for t in re.findall(r"[一-鿿]+", t) for i in range(len(t) - 1)}  # noqa: E731
    out = []
    for text, nums in claims(answer):
        cited = [s for n in nums if (s := sources.get(n))]
        if not cited or ONLY_TITLE.search(text):
            continue
        want = pairs(text)
        if not any(len(want & pairs(p)) >= min(_ABOUT, len(want)) for s in cited for p in _stories(s.text)):
            out.append(text.strip("*# 0123456789.、")[:24])
    return out


_RELATIVE_YEAR = re.compile(r"(今年|去年|明年)(\s*)(1[0-2]|0?[1-9])\s*月(?:\s*(3[01]|[12]\d|0?[1-9])\s*[日号])?")
_FULL_DATE = re.compile(r"(20\d\d)\s*[年/.-]\s*(1[0-2]|0?[1-9])\s*[月/.-](?:\s*(3[01]|[12]\d|0?[1-9])(?!\d))?")
_YEAR_OF = {"今年": 0, "去年": -1, "明年": 1}


def put_year_right(answer: str, sources: Sources, today: date) -> str:
    """「今年 12 月 1 日起」而标的来源里那天写着 2025 年：换成来源写的那一年。来源里没写、或者写着好几个年份的不动。"""
    out = answer
    for text, nums in claims(answer):
        dates = [m for n in nums if (s := sources.get(n)) for m in _FULL_DATE.finditer(s.text)]
        for m in _RELATIVE_YEAR.finditer(text):
            years = {int(d[1]) for d in dates if int(d[2]) == int(m[3])
                     and (m[4] is None or (d[3] is not None and int(d[3]) == int(m[4])))}
            if len(years) == 1 and (year := years.pop()) != today.year + _YEAR_OF[m[1]]:
                out = out.replace(m[0], f"{year}年{m[2]}{m[0][len(m[1]) + len(m[2]):]}")
    return out


def cites(answer: str, sources: Sources) -> list[dict]:
    """给页面的出处：回答里标到的来源 {n, title, url, site}，按编号排（点了打开那个网站）。"""
    used = sorted({n for _, nums in claims(answer) for n in nums if sources.get(n) is not None})
    return [{"n": n, "title": s.title, "url": s.url, "site": s.site} for n in used if (s := sources.get(n))]
