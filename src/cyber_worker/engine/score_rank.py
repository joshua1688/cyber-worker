"""一列带评分的东西（电影、店、应用、书）：评分最高的几个由程序排好，并列的一起说。

和 ranking（用时、价格）分工：评分常常只差零点一、好几个一样，要第三名时后面还有同分的，不说就像只有这三个。
没写评分的不排；看不出名字的不排。"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from cyber_worker.engine.ranking import ROWS_MIN, how_many

BEST = re.compile(r"(?:评分|得分|分数|口碑)最(?:高|好)|最高分")
TOP = 5             # 告诉模型前几名（同分的都算上）
SHOWN = 8           # 同分的最多列几个
NAME = (2, 40)      # 名字的长短
_SCORE = re.compile(r"评分\s*[:：]?\s*(\d\.\d)(?![\d.])|(?<![\d.])(\d\.\d)\s*分(?![钟之])")
_TOKENS = re.compile(r"[\s,，、/：:；;｜|]+")
_CUT = re.compile(r"[｜|\n]")
_SITE = re.compile(r"[\u4e00-\u9fffA-Za-z]{1,6}")  # 「淘票票评分 9.6」里「评分」前面的站名


def _flat(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _name(head: str, labelled: bool) -> str:
    """分数前面那几个字：第一段就是名字。labelled：写成「站名评分 9.6」的，最后那个词是站名，去掉；只剩站名的没有名字。"""
    first = _CUT.split(head.strip())[0].strip()
    if not labelled or head[-1:].isspace() or first != head.strip():
        return first
    before, _, last = first.rpartition(" ")
    return before.strip() if _SITE.fullmatch(last) else first


def scores(entries: Iterable[str]) -> dict[str, float]:
    """读到的一条条 → 名字：评分。一条写着两个不同的分（两条粘在一起）的不要；读到几遍的留第一遍。"""
    out: dict[str, float] = {}
    for text in entries:
        found = list(_SCORE.finditer(text))
        if len({m[1] or m[2] for m in found}) != 1:
            continue
        name = _name(text[:found[0].start()], found[0][1] is not None)
        if NAME[0] <= len(_flat(name)) <= NAME[1]:
            out.setdefault(name, float(found[0][1] or found[0][2]))
    return out


def _by_score(got: Mapping[str, float]) -> list[tuple[float, list[str]]]:
    return [(v, [n for n, x in got.items() if x == v]) for v in sorted(set(got.values()), reverse=True)]


def digest(entries: Iterable[str], request: str) -> str:
    """用户要评分最高的：告诉模型前几名。不是比评分的、不够一列的是空的。"""
    if not BEST.search(request) or len(got := scores(entries)) < ROWS_MIN:
        return ""
    out, told = [], 0
    for value, names in _by_score(got):
        more = f" 等 {len(names)} 个" if len(names) > SHOWN else ""
        out.append(f"{value:g} 分：{'、'.join(names[:SHOWN])}{more}{'（并列）' if len(names) > 1 else ''}")
        if (told := told + len(names)) >= max(TOP, how_many(request, BEST)):
            break
    return ("程序按评分排好了（没写评分的没算），说评分最高照这个，不合用户条件的跳过，同分的要说是并列：" + "；".join(out))


def leaders(entries: Iterable[str], request: str) -> dict[str, str]:
    """用户要的那几个：名字 → 读到的那一条，和最后一名同分的也算上。不是比评分的是空的。"""
    entries = list(entries)
    n = how_many(request, BEST) or 1
    out: list[str] = []
    if BEST.search(request) and len(got := scores(entries)) >= ROWS_MIN:
        for _, names in _by_score(got):
            if len(out) >= n:
                break
            out += names
    return {name: next((t for t in entries if t.strip().startswith(name)), "") for name in out}


def spread(query: str, rows: Mapping[str, str], most: int) -> list[str]:
    """搜的是其中一个的某样东西（「甲片 剧情」）→ 另外几个同样的搜法。看不出搜的是谁、只搜名字的是空的。
    rows：名字 → 读到的那一条。只有它那条里写着的词（主演、店址）是它自己的，不带给别的。"""
    names, words = list(rows), query.split()
    whole = _flat(query)
    asked = next((n for n in names if _flat(n) in whole), "")
    own = {_flat(x) for x in _TOKENS.split(rows.get(asked, ""))}
    about = [w for w in words if _flat(w) and _flat(w) not in _flat(asked) and _flat(w) not in own]
    if not asked or not about:
        return []
    return [f"{n} {' '.join(about)}" for n in names if n != asked and _flat(n) not in whole][:most]


def left_ties(answer: str, entries: Iterable[str], request: str) -> str:
    """回答列的几个里，最后一名还有同分的没提：补在后面的一句。都说到了的是空的（只说了列出的几个并列，还是漏了）。"""
    n = how_many(request, BEST)
    if n < 1 or len(got := scores(entries)) < ROWS_MIN:
        return ""
    flat = _flat(answer)
    listed = {k: v for k, v in got.items() if _flat(k) in flat}
    if len(listed) != n:
        return ""
    last = min(listed.values())
    others = [k for k, v in got.items() if v == last and k not in listed]
    if not others:
        return ""
    more = f" 等 {len(others)} 个" if len(others) > SHOWN else ""
    return f"「{'」「'.join(others[:SHOWN])}」{more}也是 {last:g} 分，和上面 {last:g} 分的并列。"
