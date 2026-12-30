"""出处核对（attribution / claim verification）：回答里带数字、带资格的说法，和标的来源逐条对一遍。

数在来源里有，不等于说的是同一样东西：换了对象、换了条件，就照来源的原话改；来源里根本没写，就去掉。
模型只指出哪条不对、来源原话是哪句；原话在不在来源里、改法有没有多出数字，由程序核对，对不上的意见不采纳。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from cyber_worker.engine.cite import MARK, NOT_FOUND, URL, Sources, strip
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMCancelled, LLMError, LLMTooLong, LLMUnavailable, Message

CLAIMS_MAX = 24     # 一次最多核对几句
WIDE = 15           # 说「没写」的那几句再对一遍时，挑这么多句
SENTENCES = 5       # 每句说法从每个来源里挑几句最相关的给模型看
SOURCES_MAX = 4     # 一句标了很多来源的，只看前几个；没标的，看最相关的几个
SHORT = 4           # 比这还短的不成一句说法
SNIPPET = 600       # 来源比这短：多半只看过搜索摘要，没打开过
PAGE_MAX = 20000    # 打开来源核对时最多读多少字
SECONDS = 30.0      # 最多等多久，等不到就照原样交

_SENT = re.compile(rf"(?:{URL}|[^。！？!?；;\n])+[。！？!?；;]*(?:\s*[\[【［]\d{{1,2}}[\]】］])*")  # 网址里的「?」不断句
_PREFIX = re.compile(r"^\s*(?:#{1,6}\s*|>\s*|\[![^\]]*\]\s*|[-*•]\s+|\d+[.、)）]\s*(?!\d))*")
_NUM = re.compile(r"\d+(?:[.,]\d+)*")
_FIGURE = re.compile(r"\d\s*(?:%|％|[元块万亿分名位岁年月周天日次根]|个|小时|分钟|毫|"
                     r"mg|ml|公斤|kg|斤|℃|度)|百分之|[一二两三四五六七八九十]成")
_STATUS = re.compile(r"处方|医保|报销|自费|禁用|禁忌|不能用|有资格|没资格|资质|三甲|定点|"
                     r"批准|备案|认证|"
                     r"法律|法规|规定|必须|有权|无权|违法|无效|免费|补贴|排名|第[一二三]")
_NOT_CLAIM = re.compile(r"[？?]\s*$|^(?:建议|记得|最好|可以|别|不要|先|去|问|带)")
_WORDS = re.compile(r"[\W_]+")

# 只能往稳里改：提醒风险、说没有证据的词不能改没了，说效果好的词不能多出来
_CAUTION = re.compile(r"风险|副作用|不良反应|损伤|禁用|禁忌|慎用|不能|不要|不建议|不可|没有[^，。；]{0,8}(?:证据|依据)|缺乏|"
                      r"不明确|没用|无效|遵医嘱|医生|监测|不保证|不赔|不退|不报|自费|违法")
_BENEFIT = re.compile(r"有效|改善|辅助|见效|治愈|能治|安全|放心|首选|最好|显著|明显提高|保证|一定能|包过|稳上")

ASK = """下面是一份回答里的几句话，每句后面附着它标的来源里最相关的原文。逐句在原文里找依据。
- ok：先找支持它的。原文里只要有一句支持就是 ok，哪怕别处另有说法。
  这句话里每一样都要有：列了三样、原文只有两样，就是 absent，fix 留下有的那两样。
- moved：原文有这个数或这个说法，可说的是另一样东西、另一类人、另一种做法或另一个条件，被安到了别的上面。
  说的是谁，要连着小标题和上一句看。
- absent：给出的原文里没写这个意思。常识里是对的、猜得出来的，原文没写也算 absent。
换了说法、少写了细节、四舍五入，算 ok。写给用户的建议、提醒，用户自己说过的情况，也算 ok。
每句都要写一条，按顺序：i（第几句）、quote（先抄原文：ok 抄能证明它的几个字，15 字以内；moved 抄真正讲这件事的那一整句；
都一字不改，absent 写空的）、kind；moved 和 absent 再写
fix（把这句话改对：moved 照 quote 写清是什么、对谁、什么条件；
  absent 去掉没依据的那部分，整句都没依据就写空的）。
只回一个 JSON 对象：{{"checks": [{{"i": 1, "quote": "…", "kind": "ok"}}, {{"i": 2, "quote": "…", "kind": "moved", "fix": "…"}}]}}
{said}
{items}"""


@dataclass(frozen=True)
class Claim:
    start: int
    end: int
    text: str                 # 去掉编号、列表记号的那句
    nums: tuple[int, ...]     # 标的来源；没标是空的
    topic: str = ""           # 在哪个小标题下面
    raw: str = ""             # 原样的那句（编号、加粗都在，行首的列表记号不算）
    before: str = ""          # 同一段里的前一句：这句省了主语时，说的是谁写在那里


@dataclass(frozen=True)
class Finding:
    claim: Claim
    kind: str                 # moved / absent / unread（来源打不开，没核对，不改）
    fix: str                  # 改好的那句；空的 = 去掉


def _bare(text: str) -> str:
    return _WORDS.sub("", text).lower()


def _pairs(text: str) -> set[str]:
    bare = _bare(text)
    return {bare[i:i + 2] for i in range(len(bare) - 1)}


def sentences(answer: str) -> list[tuple[Claim, bool]]:
    """回答拆成一句句：（这句，是不是小标题）。"""
    out: list[tuple[Claim, bool]] = []
    topic = before = ""
    line_end = 0
    for m in _SENT.finditer(answer):
        prefix = _PREFIX.match(m[0])
        head = prefix[0] if prefix else ""
        raw = m[0][len(head):]
        text = strip(raw).strip()
        if not _bare(text):
            continue
        heading = "#" in head or bool(re.fullmatch(r"\*\*[^*]+\*\*[：:]?", text))
        if heading:
            topic = text.strip("*：: ")
        nums = tuple(dict.fromkeys(int(x) for x in MARK.findall(m[0])))
        prior, before = ("" if "\n" in answer[line_end:m.start()] else before), text.replace("*", "")
        line_end = m.end()
        out.append((Claim(m.start() + len(head), m.end(), text, nums, topic, raw, prior), heading))
    return out


def checkable(answer: str, own: str = "") -> list[Claim]:
    """回答里值得核对的说法：标了出处又带数量的，和讲资格、规定的（没标也算）。建议、问句、说没查到的不算。"""
    said = set(_NUM.findall(own))
    out: list[Claim] = []
    for c, heading in sentences(answer):
        plain = c.text.replace("*", "")
        if heading or NOT_FOUND.search(c.text) or _NOT_CLAIM.search(plain) or len(_bare(plain)) < SHORT:
            continue
        if _STATUS.search(c.text) or (c.nums and _FIGURE.search(c.text)
                                      and any(n not in said for n in _NUM.findall(c.text))):
            out.append(c)
    return out[:CLAIMS_MAX]


def excerpt(claim: Claim, text: str, most: int = SENTENCES) -> str:
    """来源里和这句最相关的几句，连同各自的前一句（说的是谁、什么条件常写在前面），按原来的先后。"""
    sentences = [s.strip() for s in re.findall(r"[^。！？!?；;\n]+[。！？!?；;]*", text) if s.strip()]
    want, figures = _pairs(claim.before + claim.text), set(_NUM.findall(claim.text))
    score = [len(want & _pairs(s)) + 3 * len(figures & set(_NUM.findall(s))) for s in sentences]
    best = sorted(range(len(sentences)), key=lambda i: -score[i])[:most]
    keep = sorted({j for i in best if score[i] for j in (i - 1, i) if j >= 0})
    return "".join(sentences[i] if sentences[i][-1] in "。！？!?；;" else sentences[i] + "。" for i in keep)


def _cited(claim: Claim, sources: Sources) -> list[int]:
    if claim.nums:
        return [n for n in claim.nums if sources.get(n)][:SOURCES_MAX]
    want = _pairs(claim.text)
    ranked = sorted(sources.items, key=lambda s: -len(want & _pairs(excerpt(claim, s.text))))
    return [s.n for s in ranked[:SOURCES_MAX]]


def _accept(raw: dict, claim: Claim, seen: str, own: str) -> Finding | None:
    """模型的一条意见能不能信：原话真在来源里、改法没多出数字。"""
    kind, quote, fix = str(raw.get("kind")), str(raw.get("quote") or ""), str(raw.get("fix") or "").strip()
    allowed = set(_NUM.findall(quote)) | set(_NUM.findall(own))
    if kind == "moved":
        if len(_bare(quote)) < 6 or _bare(quote) not in _bare(seen) or _bare(fix) == _bare(claim.text):
            return None
        fixed = fix if fix and set(_NUM.findall(fix)) <= allowed else quote
        return Finding(claim, kind, fixed) if steady(claim.text, fixed) else None
    if kind != "absent":
        return None
    if _bare(fix) == _bare(claim.text):  # 说没写，改法却原样抄回来：等于没意见
        return None
    shorter = fix and len(fix) < len(claim.text) and set(_NUM.findall(fix)) <= set(_NUM.findall(claim.text))
    fixed = fix if shorter else ""
    return Finding(claim, kind, fixed) if steady(claim.text, fixed) else None


def steady(old: str, new: str) -> bool:
    """改法是不是往稳里改：原来提醒的风险、说没有证据的话都还在，没多出说效果好的话。"""
    kept = {m[0] for m in _CAUTION.finditer(new)}
    lost = [m[0] for m in _CAUTION.finditer(old) if m[0] not in kept]
    praised = {m[0] for m in _BENEFIT.finditer(new)} - {m[0] for m in _BENEFIT.finditer(old)}
    return not lost and not praised


def verify(llm: LLM, answer: str, sources: Sources, own: str = "",
           read: Callable[[str], str] | None = None) -> list[Finding]:
    """逐条核对，返回对不上的。read：只看过搜索摘要的来源，说「没写」之前先打开那一页再对一次。问不到模型就当没问题。"""
    todo = checkable(answer, own)
    if not todo or not sources.items:
        return []
    found = _ask(llm, todo, sources, own)
    doubted = [f.claim for f in found if f.kind == "absent"]
    if not doubted:
        return found
    thin = [s for n in {n for c in doubted for n in _cited(c, sources)}
            if (s := sources.get(n)) and len(s.text) < SNIPPET]
    unopened: set[int] = set()  # 只有搜索摘要、那一页又打不开的
    if read and thin:
        with ThreadPoolExecutor(len(thin)) as pool:
            opened = list(pool.map(read, [s.url for s in thin]))
        for s, text in zip(thin, opened, strict=True):
            s.text = max(s.text, text, key=len)
            if not text:
                unopened.add(s.n)
    known = [c for c in doubted if not set(_cited(c, sources)) <= unopened]
    unread = [Finding(c, "unread", c.text) for c in doubted if c not in known]
    again = _ask(llm, known, sources, own, WIDE) if known else []  # 多给几段原文再对一遍：两遍都说没写才去掉
    return [f for f in found if f.kind != "absent"] + again + unread


def _ask(llm: LLM, todo: list[Claim], sources: Sources, own: str, most: int = SENTENCES) -> list[Finding]:
    seen, items = [], []
    for i, c in enumerate(todo, 1):
        parts = [(n, excerpt(c, s.text, most)) for n in _cited(c, sources) if (s := sources.get(n))]
        seen.append("\n".join(t for _, t in parts))
        items.append(f"第 {i} 句{f'（在「{c.topic}」下面）' if c.topic else ''}"
                     + (f"（接着上一句「{c.before}」说的）" if c.before else "") + f"：{c.text}\n"
                     + "\n".join(f"  来源 [{n}]：{t or '（没有相关的内容）'}" for n, t in parts))
    said = f"用户自己说的：{own}" if own else ""
    try:
        raw = ask_json(llm, [Message("user", ASK.format(said=said, items="\n\n".join(items)))],
                       retries=0, temperature=0, think=False, max_seconds=SECONDS)
    except LLMCancelled:
        raise
    except (LLMTooLong, LLMUnavailable, LLMError):
        return []
    out: dict[int, Finding] = {}
    for x in (raw or {}).get("checks") or []:
        at = x.get("i") if isinstance(x, dict) else None
        if isinstance(at, int) and 1 <= at <= len(todo) and (f := _accept(x, todo[at - 1], seen[at - 1], own)):
            out[at] = f
    return [out[k] for k in sorted(out)]


def apply(answer: str, found: list[Finding]) -> str:
    """照核对的结果改回答：改对的那句换上、出处编号留着；没依据的去掉，整行都没了就去掉这一行。"""
    for f in sorted((x for x in found if x.kind != "unread"), key=lambda x: -x.claim.start):
        c = f.claim
        marks = "".join(f"[{n}]" for n in c.nums)
        new = f.fix and f.fix.rstrip() + marks
        answer = answer[:c.start] + new + answer[c.end:]
    lines = [ln for ln in answer.split("\n") if not ln.strip() or _PREFIX.sub("", ln, count=1).strip()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
