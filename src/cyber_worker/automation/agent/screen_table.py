"""做一件事时画面上出现过的表格：翻页、加载更多的行接到一起，写成 csv 交给 calc 筛、合计、另存。"""

from __future__ import annotations

import csv
from collections.abc import Sequence
from pathlib import Path

from cyber_worker.automation import table_query

NAME = "画面"  # calc 的 file 写它，就是画面上这张表
EACH = "用户问了几样就一样算一次，不要自己照着画面数：几十行里很容易漏"
ROWS_TOLD = 15  # 行数够这么多才告诉模型：更短的它看一眼自己写更快
COLUMNS_TOLD = 8
GRID_CHARS = 1500  # 有空格子的小表按列写给模型，最多写这么多字

Row = list[str]


class ScreenTable:
    """同一个表头的行：一页一份。"""

    def __init__(self) -> None:
        self.head: Row = []
        self.pages: list[list[Row]] = []
        self.after: list[str] = []  # 每一页是做完哪一步看到的

    def add(self, table: Sequence[Row], after: str = "") -> None:
        if len(table) < 2:
            return
        head, rows = table_query.split_head([list(r) for r in table])
        if head != self.head:
            self.head, self.pages, self.after = head, [rows], [after]
            return
        seen = {tuple(r) for r in rows}
        for i, page in enumerate(self.pages):
            old = {tuple(r) for r in page}
            both = len(old & seen)
            if len(rows) < len(page) and both == len(seen):  # 筛过、搜过，剩下几行：只算现在这些
                self.pages, self.after = [rows], [after]
                return
            if both * 2 >= min(len(old), len(seen)):  # 还是这一页：多加载了几行、改了一格、换了排序
                self.pages[i] = rows
                return
        self.pages.append(rows)
        self.after.append(after)

    @property
    def rows(self) -> list[Row]:
        return [r for page in self.pages for r in page]

    def note(self) -> str:
        n = len(self.rows)
        if n < ROWS_TOLD or self._small():
            return self._grid()
        names = "、".join(c for c in self.head[:COLUMNS_TOLD] if c)
        pages = f"（看过的 {len(self.pages)} 页接在一起）" if len(self.pages) > 1 else ""
        return (f"画面上这张表程序已经整张记下：{n} 行{pages}，列有 {names}。要存成文件、筛选、数个数、合计、排大小，"
                f"用 calc 的 file 写「{NAME}」，不要一格格抄。{EACH}")

    def _small(self) -> bool:
        return all(len(p) < ROWS_TOLD for p in self.pages)

    def _grid(self) -> str:
        """课表、排班、日程这类有空格子的小表：画面上的字看不出空在哪一列，按列写清楚。没有空格子、写不下是空的。"""
        if not 3 <= len(self.head) <= COLUMNS_TOLD or not all(self.head[1:]) or not any(
                not c for p in self.pages for r in p for c in r[1:]):
            return ""
        shown = []
        for page, after in zip(self.pages, self.after, strict=True):
            rows = "\n".join(f"{r[0]}：" + "，".join(
                f"{h} {c or '空'}" for h, c in zip(self.head[1:], r[1:], strict=False)) for r in page)
            shown.append((f"〔{after}以后看到的〕\n" if after and len(self.pages) > 1 else "") + rows)
        text = "\n".join(shown)
        return "" if len(text) > GRID_CHARS else f"画面上这张表程序按行列认好了，照它看，不用再放大：\n{text}\n"

    def write(self, folder: Path) -> Path:
        return write_rows(folder, [self.head, *self.rows])


def write_rows(folder: Path, rows: Sequence[Row]) -> Path:
    path = folder / f"{NAME}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)
    return path
