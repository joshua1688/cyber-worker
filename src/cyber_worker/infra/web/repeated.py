"""网页上一条条重复的东西（车次、商品、榜单）拼成一行一条（repeated-sibling folding）。

这种列表常常每个格子一个 div，转成文字就是一格一行：几十条连成一长串，模型会看漏、把上一条的价格安到下一条上。
每条从哪到哪由网页结构说了算：同一层里反复出现、标签和 class 都一样的块就是一条。只拼短格子，成段的文字不动。
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

ROWS_MIN = 4      # 同一层里至少这么多块一样的，才算列表
CELLS_MIN = 3     # 一条至少几格；一两格的本来就看得清
CELL_MAX = 40     # 一格最多多少字，再长的是文章
LINE_MAX = 300
MOST = 0.7        # 一组里至少这么多块像一条条的，整组才拼
_FIGURE = re.compile(r"\D{0,3}\d[\d.,:：%/-]*\D{0,3}")  # 06:56、¥78、264万、第3名
_ITEMS, _LISTS = {"li", "dt", "dd"}, {"ul", "ol", "dl", "menu"}
_TABLE = {"tr", "td", "th", "tbody", "thead", "tfoot"}  # 真表格另有办法合（lookup._rows）


@dataclass
class Box:
    """网页里的一块：它的文字是 parts[start:end]。"""
    look: tuple[str, str]  # 标签 + class
    start: int
    end: int = -1
    inside: list[Box] = field(default_factory=list)


class Boxes:
    """边解析边记下每一块的起止和谁套着谁。没写结束标签的（<li>、<p>）跟着外面那块一起结束。"""

    def __init__(self) -> None:
        self.root = Box(("", ""), 0)
        self._open = [self.root]

    def opened(self, tag: str, attrs: list, at: int) -> None:
        self._end_before(tag, at)
        box = Box((tag, " ".join(sorted((dict(attrs).get("class") or "").split()))), at)
        self._open[-1].inside.append(box)
        self._open.append(box)

    def _end_before(self, tag: str, at: int) -> None:
        """下一条开始，上一条就结束（浏览器也这么认）：<li>、<dd> 到同一个列表为止，<p> 只看紧挨着的。"""
        if tag in _ITEMS:
            for box in reversed(self._open[1:]):
                if box.look[0] in _LISTS:
                    return
                if box.look[0] in _ITEMS:
                    self.closed(box.look[0], at)
                    return
        elif tag == "p" and self._open[-1].look[0] == "p":
            self.closed("p", at)

    def closed(self, tag: str, at: int) -> None:
        if not any(b.look[0] == tag for b in self._open[1:]):
            return
        while True:
            box = self._open.pop()
            box.end = at
            if box.look[0] == tag:
                return

    def done(self, at: int) -> Box:
        for box in self._open:
            box.end = at
        return self.root


def _cells(parts: list[str], start: int, end: int) -> list[str]:
    cells = (re.sub(r"\s+", " ", x).strip() for x in "".join(parts[start:end]).split("\n"))
    return [x for x in cells if x]


def _is_row(cells: list[str]) -> bool:
    """像不像一条：几格都短，而且有时间、价格、名次这样的格子。几条并排的新闻标题没有，各是各的。"""
    if not any(map(_FIGURE.fullmatch, cells)):
        return False
    return len(cells) >= CELLS_MIN and max(map(len, cells)) <= CELL_MAX and sum(map(len, cells)) + 3 * len(cells) <= LINE_MAX


def _units(boxes: list[Box], look: tuple[str, str]) -> list[tuple[int, int]]:
    """这种块每一条的起止。后面总跟着同一种别的块（车次下面是它的票价），就算同一条。"""
    at = [i for i, b in enumerate(boxes) if b.look == look]
    after = Counter(boxes[i + 1].look for i in at if i + 1 < len(boxes) and boxes[i + 1].look != look)
    mate, n = after.most_common(1)[0] if after else (look, 0)
    paired = n >= MOST * len(at) and n >= MOST * sum(b.look == mate for b in boxes)
    return [(boxes[i].start, boxes[i + 1].end if paired and i + 1 < len(boxes) and boxes[i + 1].look == mate else boxes[i].end)
            for i in at]


def fold(parts: list[str], root: Box) -> None:
    """把 parts 里认得准的列表就地拼成一行一条。外面那层拼得成就不看里面的。"""
    waiting = [root]
    while waiting:
        box = waiting.pop()
        kids = [b for b in box.inside if b.end > b.start and any(p.strip() for p in parts[b.start:b.end])]
        folded: list[tuple[int, int]] = []
        for look, n in Counter(b.look for b in kids).most_common():
            if n < ROWS_MIN or look[0] in _TABLE:
                continue
            units = [u for u in _units(kids, look) if not any(a < u[1] and u[0] < b for a, b in folded)]
            rows = [(u, _cells(parts, *u)) for u in units]
            good = [(u, cells) for u, cells in rows if _is_row(cells)]
            if len(good) < ROWS_MIN or len(good) < MOST * len(rows):
                continue
            for (start, end), cells in good:
                parts[start:end] = ["\n" + " | ".join(cells) + "\n", *[""] * (end - start - 1)]
                folded.append((start, end))
        waiting += [b for b in kids if not any(a <= b.start and b.end <= z for a, z in folded)]
