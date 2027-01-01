"""列过的控件：翻过去以后模型还能用原来的编号点它，不用一屏屏找回来。

网页会把同一个控件换成别的内容（长列表复用行），所以认回来之前要核对：还在这个窗口里、自己的字没变、
同一行的字也没变（一排「收藏」「删除」长得一样，只有同行的字分得出是哪一条）。对不上就不认。
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from cyber_worker.automation.io.mac import ax

KEEP = 2000      # 最多记这么多个，旧的先忘
SAME_CHARS = 40  # 核对字时比开头这么多个：后面的可能被截断过
MATES = 8        # 同一行最多核对这么多项
UP_MAX = 80      # 从控件往外找窗口，最多这么多层


@dataclass(frozen=True)
class Item:
    element: object
    label: str           # 当时列给模型的字（带勾选、展开这些记号）
    text: str            # 控件自己的字
    row: tuple[str, ...]  # 同一行有字的编号


class Listed:
    def __init__(self, text_of: Callable[[object], str]) -> None:
        self._text_of = text_of
        self._items: dict[str, Item] = {}

    def remember(self, shown: list[tuple[str, str]], seen: Mapping[str, object], texts: Mapping[str, str],
                 groups: Mapping[str, int]) -> None:
        rows: dict[int, list[str]] = {}
        for ref, _ in shown:
            if ref in groups and texts.get(ref):
                rows.setdefault(groups[ref], []).append(ref)
        for ref, label in shown:
            if ref in texts:
                row = tuple(rows.get(groups.get(ref, -1), ())[:MATES])
                self._items.pop(ref, None)  # 重新排到最后：最近看过的最后忘
                self._items[ref] = Item(seen[ref], label, texts[ref], row)
        while len(self._items) > KEEP:
            self._items.pop(next(iter(self._items)))

    def labels(self) -> dict[str, str]:
        return {ref: item.label for ref, item in self._items.items()}

    def recall(self, ref: str, window: object) -> Item | None:
        item = self._items.get(ref)
        if item is None or not self._same(item) or not _inside(item.element, window):
            return None
        mates = [self._items[r] for r in item.row if r in self._items]
        return item if all(self._same(m) for m in mates) else None

    def _same(self, item: Item) -> bool:
        return ax.frame_of(item.element) is not None and self._text_of(item.element)[:SAME_CHARS] in item.text


def _inside(element, window) -> bool:
    for _ in range(UP_MAX):
        if element is None:
            return False
        if element == window:
            return True
        element = ax.attr(element, "AXParent")
    return False
