"""滚着看过的一列卡片（商品、房源、车次）：一条一行记下来，交给 calc 按条件筛、排，不让模型在脑子里逐条核对。

只管这一次从头滚下来的：点过、搜过、打开了别的，画面就换了，从头记。
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from cyber_worker.automation.agent.screen_table import EACH, NAME, ROWS_TOLD
from cyber_worker.engine import row_facts

WHOLE = "整条"     # 这一条所有的字
CARDS_TOLD = 15    # 够这么多条才告诉模型：更少的它看一眼就行
COLUMN_SHARE = 0.6  # 这么多条都写着的数，才单独成一列
SCROLLS = ("滚动", "读", "找「")  # 这些步做完还是同一列


class ScreenCards:
    def __init__(self) -> None:
        self._cards: list[dict[str, str]] = []  # 每条：编号 → 字
        self._where: dict[str, int] = {}        # 编号 → 第几条

    def look(self, seen: Iterable[tuple[str, str]], groups: Mapping[str, int], step: str = "", moved: bool = False) -> None:
        """看到一屏。step：上一步叫什么；moved：上一步动过画面。"""
        if moved and not step.startswith(SCROLLS):
            self.__init__()  # type: ignore[misc]
        self.add(seen, groups)

    def add(self, seen: Iterable[tuple[str, str]], groups: Mapping[str, int]) -> None:
        """同一条的字和按钮归在一起；半截露在边上的，滚出来以后补全。"""
        here: dict[int, list[tuple[str, str]]] = {}
        for ref, text in seen:
            if (g := groups.get(ref)) is not None:
                here.setdefault(g, []).append((ref, text))
        for parts in here.values():
            at = next((self._where[r] for r, _ in parts if r in self._where), None)
            if at is None:
                at = len(self._cards)
                self._cards.append({})
            card = self._cards[at]
            card.update(parts)
            self._where.update(dict.fromkeys((r for r, _ in parts), at))

    def table(self) -> tuple[list[str], list[list[str]]]:
        """（列名，一条一行）；不是一列能比的东西是空的。"""
        whole = [" | ".join(dict.fromkeys(t.strip() for t in card.values() if t.strip())) for card in self._cards]
        found = [row_facts.first_values(t) for t in whole]
        kinds = Counter(k for f in found for k in f)
        if not kinds:
            return [], []
        main = kinds.most_common(1)[0][0]
        rows = [(t, f) for t, f in zip(whole, found, strict=True) if main in f]  # 导航、标题没有这个数
        columns = [k for k, n in kinds.most_common() if n >= COLUMN_SHARE * len(rows)]
        return [WHOLE, *columns], [[t, *(f.get(k, "") for k in columns)] for t, f in rows]

    def note(self) -> str:
        head, rows = self.table()
        if len(rows) < CARDS_TOLD:
            return ""
        numbers = "、".join(head[1:])
        return (f"滚着看过的这一列程序已经一条条记下：{len(rows)} 条，列有 {'、'.join(head)}。要按条件挑、数个数、排大小，"
                f"用 calc 的 file 写「{NAME}」：where 里对「{WHOLE}」写 has（要有的字）、lacks（不能有的字），一个词一项；"
                f"{numbers}写 min / max，of 写它、count 写 -5 就是最小的 5 条。{EACH}")


def keep(run: Any, driver: Any, seen: Iterable[tuple[str, str]]) -> None:
    """程序自己滚、自己翻页时，每到一屏记一次画面上的表格和卡片：这几屏不经过模型那一步，不记就漏了中间的页。"""
    table, cards = getattr(run, "screen_table", None), getattr(run, "screen_cards", None)
    rows: list[list[str]] = getattr(driver, "table_rows", list)()
    if table is not None and rows:
        table.add(rows)
    if cards is not None:
        cards.add(seen, getattr(driver, "groups", dict)())


def how_to_answer(run: Any) -> str:
    """读完以后怎么用：内容已经一行行记下了，挑和算就直接交给 calc，不让模型先自己从头对一遍。"""
    table, cards = getattr(run, "screen_table", None), getattr(run, "screen_cards", None)
    kept = len(table.rows) if table is not None and len(table.rows) >= ROWS_TOLD else 0
    kept = kept or (len(cards.table()[1]) if cards is not None and cards.note() else 0)
    if not kept:
        return "照着回答"
    return (f"归纳、说大意的照着回答；按条件挑、数个数、算、比大小的，{kept} 行程序都记下了，"
            f"下一步直接用 calc 的 file 写「{NAME}」，不用自己先挑一遍")
