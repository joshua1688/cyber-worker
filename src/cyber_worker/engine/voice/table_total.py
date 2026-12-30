"""表格的合计（column total）：表里的价格改了以后，写在后面的合计和「剩多少」跟着改同样多。

合计和表对得上的写成新的和，对不上的只挪差额；模型原来加得对不对归 figures.wrong_total 判断。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_PRICE_HEAD = re.compile(r"价|多少钱|费用|花费|金额")
_UNIT_HEAD = re.compile(r"单价")
_SPREAD = re.compile(r"(\d+(?:\.\d+)?)(?:(\s*(?:[-–—~～]|到|至)\s*)(\d+(?:\.\d+)?))?")
_TOTAL = re.compile(r"(?:合计|总计|总共|一共|共计|加起来)[^\d\n]{0,8}?(?=\d)")
_LEFT = re.compile(r"(?:剩下?|还剩|余)[^\d\n，。]{0,4}?(?=\d)")
_SENTENCE_END = re.compile(r"[。！？\n]|\*\*")
SUM_NEAR = 0.1  # 取了整的合计，差这么多以内算和表对得上
_CITE = re.compile(r"\[\d{1,2}\]")


@dataclass(frozen=True)
class _Table:
    low: float
    high: float
    end: int  # 表格最后一行在第几行


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _tables(lines: list[str]) -> list[_Table | None]:
    """每张表价格那一列的和；没有价格列、有一格没写数的是 None。"""
    out: list[_Table | None] = []
    i = 0
    while i < len(lines):
        if not lines[i].lstrip().startswith("|"):
            i += 1
            continue
        first = i
        while i < len(lines) and lines[i].lstrip().startswith("|"):
            i += 1
        head = _cells(lines[first])
        col = next((k for k, h in enumerate(head) if _PRICE_HEAD.search(h) and not _UNIT_HEAD.search(h)), None)
        rows = [_cells(x) for x in lines[first + 2:i] if not _TOTAL.search(x)]
        found = [_SPREAD.search(_CITE.sub("", r[col])) if col is not None and col < len(r) else None for r in rows]
        spreads = [(float(m[1]), float(m[3] or m[1])) for m in found if m]
        out.append(_Table(sum(a for a, _ in spreads), sum(b for _, b in spreads), i - 1)
                   if len(spreads) >= 2 and len(spreads) == len(rows) else None)
    return out


def _near(a: float, b: float) -> bool:
    return b > 0 and abs(a - b) <= b * SUM_NEAR


def _say(low: float, high: float, dash: str | None) -> str:
    return f"{low:.0f}" if round(low) == round(high) else f"{low:.0f}{dash or '–'}{high:.0f}"


def _shift(line: str, old: _Table, new: _Table, *, first: bool) -> str:
    """这一行里的合计跟着表走：原来就和表对得上的写成新的和，对不上的（算了运费之类）挪同样多。
    「剩多少」减去差额；不够了就写超出多少，后面拿余钱打算的那半句去掉。first：紧跟着表的那一处，别处的要和原来的和对得上才动。"""
    total = _TOTAL.search(line)
    if not total or not (m := _SPREAD.match(line, total.end())):
        return line
    low, high = float(m[1]), float(m[3] or m[1])
    fits = _near((low + high) / 2, (old.low + old.high) / 2)
    if not fits and not first:
        return line
    a, b = (new.low, new.high) if fits else sorted((low + new.low - old.low, high + new.high - old.high))
    rest = line[m.end():]
    if (left := _LEFT.search(rest)) and (n := _SPREAD.match(rest, left.end())):
        still = float(n[1]) + (low + high) / 2 - (a + b) / 2
        if still > 0:
            rest = rest[:left.end()] + f"{still:.0f}" + rest[n.end():]
        else:
            stop = _SENTENCE_END.search(rest, n.end())
            rest = rest[:left.start()] + f"超出预算约 {-still:.0f} 元" + (rest[stop.start():] if stop else "")
    return line[:m.start()] + _say(a, b, m[2]) + rest


def carry(before: str, after: str) -> str:
    """after 是改过价格的 before：表的和变了，它后面的合计、别处再提到的同一个合计都跟着变。"""
    lines = after.split("\n")
    old, new = _tables(before.split("\n")), _tables(lines)
    if len(old) != len(new):
        return after
    for a, b in zip(old, new, strict=True):
        if a is None or b is None or (a.low, a.high) == (b.low, b.high):
            continue
        stop = next((i for i in range(b.end + 1, len(lines)) if lines[i].lstrip().startswith(("|", "#"))), len(lines))
        near = next((i for i in range(b.end, stop) if _TOTAL.search(lines[i])), None)
        for i, line in enumerate(lines):
            if i == near or (len(new) == 1 and not line.lstrip().startswith("|")):  # 几张表时分不清别处说的是哪张
                lines[i] = _shift(line, a, b, first=i == near)
    return "\n".join(lines)
