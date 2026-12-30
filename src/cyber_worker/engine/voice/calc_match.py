"""表格里的数和计算工具算出来的对一遍：算过「基础养老金_18年」，表里「18年」那行「基础养老金」那格就该是那个数。

只比名字对得上行和列的格子；写的数在别的算式结果里有，也算对得上。
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from cyber_worker.engine.cite import MARK

NEAR = 0.01   # 差这么多以内是取整
SHOWN = 4     # 一次最多说几处
HEAD = "算好了："   # calc 一次算几个式子时，结果开头的字
_RESULT = re.compile(r"^([^：\n]+)：.* = (-?\d+(?:\.\d+)?)$", re.M)
_PARTS = re.compile(r"[_\s\-—–/·、,，（）()：:]+")
_CELL = re.compile(r"[\s约≈~～¥￥]*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万|[%％])?\s*(?:元|块)?(?:/月|/年)?\s*")


def results(done: Iterable[str]) -> dict[str, float]:
    """算过的每一项：名字 → 数；同一个名字算了几次，用最后一次的。"""
    return {m[1].strip(): float(m[2]) for text in done if text.startswith(HEAD) for m in _RESULT.finditer(text)}


def _in(part: str, label: str) -> bool:
    """名字里的这一段在不在行名、列名里；「2年」不算在「12年」里。"""
    return bool(re.search(rf"(?<![\d.]){re.escape(part)}" if part[:1].isdigit() else re.escape(part), label))


def _fits(said: float, unit: str, value: float) -> bool:
    if unit == "万":
        return abs(said * 1e4 - value) <= max(abs(value) * NEAR, 600)
    values = (value, value * 100) if unit in ("%", "％") else (value,)
    return any(abs(said - v) <= max(abs(v) * NEAR, 0.6 if abs(v) >= 10 else 0.06) for v in values)


def wrong_cells(answer: str, done: Iterable[str]) -> list[str]:
    """和算出来的对不上的格子，每格一句。"""
    known = results(done)
    split = {name: [p for p in _PARTS.split(name) if p] for name in known}
    out: list[str] = []
    head: list[str] = []
    for line in MARK.sub("", answer).replace("**", "").split("\n"):
        if not line.lstrip().startswith("|"):
            head = []
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not head:
            head = cells
            continue
        for title, cell in zip(head[1:], cells[1:], strict=False):
            if not (m := _CELL.fullmatch(cell)):
                continue
            said, unit = float(m[1].replace(",", "")), m[2] or ""
            named = [n for n, parts in split.items()
                     if any(_in(p, cells[0]) for p in parts) and any(_in(p, title) for p in parts)
                     and all(_in(p, cells[0]) or _in(p, title) for p in parts) and len(parts) > 1]
            if named and not any(_fits(said, unit, v) for v in known.values()):
                out.append(f"「{cells[0]}」的「{title}」写的是 {cell}，算出来是 {known[named[-1]]:g}")
    return out


def flaw(answer: str, done: Iterable[str]) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；对得上是 None。"""
    if not (cells := wrong_cells(answer, done)):
        return None
    more = f"等 {len(cells)} 处" if len(cells) > SHOWN else ""
    return (f"表格里的数和你用 calc 算的不一样：{'；'.join(cells[:SHOWN])}{more}。照算出来的写；"
            "要是当时的式子用错了，就把式子改对、用同样的名字再 calc 一遍，照新算的写。不要自己心算，用到它们的合计、结论一起改",
            "表格里有的数和算出来的对不上，用之前再算一遍")
