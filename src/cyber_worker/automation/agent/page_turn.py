"""分页的列表（下面有「下一页」）：这一页读完了才翻，翻过来回到顶上接着读。

「下一页」每一页都是同一个按钮，「点过的不再点」要连着这一页的内容一起记：翻过去内容换了，就还能点；
点了内容没换（到最后一页了）就不再点。
"""
from __future__ import annotations

import re
from typing import Any

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.continuation import MORE, kind_of
from cyber_worker.automation.agent.feed_record import is_item

NEXT = re.compile(r"下一页|下页|next page", re.I)
ABOVE = 6  # 「加载更多」上面看这么多段，有没有接出新的


def is_next(text: str) -> bool:
    return bool(NEXT.search(text))


def key(ref: str, texts: list[str], text: str) -> str:
    """点没点过按这个记。「加载更多」点完还是同一个按钮：它上面接出了新的几条，就还能再点；没接出来的不再点。"""
    if is_next(text):
        return f"{ref}{text}{hash(tuple(texts))}"
    if kind_of(text) == MORE and text in texts:
        above = texts[:texts.index(text)][-ABOVE:]
        return f"{ref}{text}{hash(tuple(above))}"
    return f"{ref}{text}"


def due(driver: Any, ref: str, got: list[tuple[str, str]]) -> bool:
    """这一屏里「下一页」下面没有这张列表的内容了：这一页读完了。列表上面也有一个的，先不点那个。"""
    rect = getattr(driver, "rect", None)
    if rect is None:
        return True
    try:
        at = rect(ref)
        below = [t for r, t in got if (box := rect(r)) is not None and box[1] > at[1] + at[3]]
    except (LiveError, KeyError, TypeError):
        return True
    return not any(is_item(t) for t in below)


def to_top(driver: Any) -> None:
    """翻过来以后多半还停在底下：回到顶上，新的一页从头读。"""
    try:
        if (driver.scroll_fraction("down") or 0) > 0:
            driver.scroll_edge("up")
    except (LiveError, AttributeError, TypeError):
        return
