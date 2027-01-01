"""画面上的表格整张读成一行行格子（连画面外的行），给筛选、合计、存文件用，不经过模型抄写。"""

from __future__ import annotations

import time

from cyber_worker.automation.feed.model import BOX, Snapshot
from cyber_worker.automation.io.mac import ax, ax_snapshot

ROWS_MIN = 6        # 行数不到这么多：模型自己看就行
ROWS_MAX = 2000
SMALL = 16          # 行数不超过这么多的表每次整张重读
SECONDS_MAX = 1.5   # 读一张表最多花多久；没读完的不给，免得当成全的
SLACK = 3.0         # 格子左边差这么多点以内算同一列


def cells_of(row: Snapshot) -> list[tuple[float, float, float, str]]:
    """一行里的格子：（左, 上, 下, 字）。格子里几段字用空格连起来。"""
    if not row.nodes:
        return []
    owner: dict[int, int] = {}  # 节点 → 它在哪个格子里（行的直接下级）
    boxes = [n for n in row.nodes[1:] if n.parent == row.nodes[0].id]
    for n in row.nodes[1:]:
        owner[n.id] = n.id if n.parent == row.nodes[0].id else owner[n.parent]
    words: dict[int, list[str]] = {b.id: [] for b in boxes}
    filled: set[int] = set()  # 自己已经有字的节点：里面的字是重复的
    for n in row.nodes[1:]:
        if n.parent in filled:
            filled.add(n.id)
        elif n.text and (n.kind != BOX or not any(c.parent == n.id for c in row.nodes)):
            words[owner[n.id]].append(n.text)
            filled.add(n.id)
    return [(b.rect[0], b.rect[1], b.rect[1] + b.rect[3], " ".join(words[b.id])) for b in boxes if b.rect is not None]


def grid(rows: list[list[tuple[float, float, float, str]]]) -> list[list[str]]:
    """按左边对齐成列；一格占几行的（合并单元格），下面几行也填上它的字。"""
    lefts: list[float] = []
    for x in sorted(c[0] for r in rows for c in r):
        if not lefts or x - lefts[-1] > SLACK:
            lefts.append(x)
    out: list[list[str]] = []
    hanging: dict[int, tuple[float, str]] = {}  # 列 → （合并的格子到哪为止, 字）
    for cells in rows:
        if not cells:
            continue
        middle = min((c[1] + c[2]) / 2 for c in cells)
        line = [text if middle < bottom else "" for bottom, text in (hanging.get(i, (0.0, "")) for i in range(len(lefts)))]
        for left, _top, bottom, text in cells:
            at = max(i for i, x in enumerate(lefts) if x - left <= SLACK)
            line[at] = text
            hanging[at] = (bottom, text)
        out.append(line)
    return [r for r in out if any(r)]


class PageTables:
    """记着上次读的样子：表没变就不重读。"""

    def __init__(self) -> None:
        self._last: dict[object, tuple[tuple, list[list[str]]]] = {}

    def read(self, elements: list) -> list[list[str]]:
        """画面上最大的那张表；没有够大的、没读完的是空的。只有一行的表是另做的表头，接在列数一样的那张上面。"""
        sizes = [(e, ax.attr(e, "AXRows") or []) for e in elements]
        body, rows = max(sizes, key=lambda s: len(s[1]), default=(None, []))
        if body is None or not ROWS_MIN <= len(rows) <= ROWS_MAX:
            self._last = {}
            return []
        if len(rows) <= SMALL:  # 切换看另一个人、另一天时常常只变中间几格，抽几行比会漏
            mark: tuple = ()
            kept = None
        else:
            mark = (len(rows), *(self._words(r) for r in (rows[0], rows[len(rows) // 2], rows[-1])))
            kept = self._last.get(body)
        if kept is None or kept[0] != mark:
            kept = (mark, self._whole(rows))
            self._last = {body: kept}
        out = kept[1]
        for e, few in sizes:
            if e is not body and len(few) == 1 and out and len(head := self._whole(few)[:1]) == 1 and len(head[0]) == len(out[0]):
                return [*head, *out]
        return out

    @staticmethod
    def _words(row) -> str:
        return "|".join(c[3] for c in cells_of(ax_snapshot.snapshot(row, seconds=SECONDS_MAX)))

    @staticmethod
    def _whole(rows: list) -> list[list[str]]:
        end = time.monotonic() + SECONDS_MAX
        read = []
        for row in rows:
            if time.monotonic() > end:
                return []
            read.append(cells_of(ax_snapshot.snapshot(row, seconds=SECONDS_MAX)))
        return grid(read)
