"""一屏一页的内容（刷视频、翻图、左右翻的页）：认出划的那块是不是翻页控件，划完有没有真的换了一页。

评论、列表一行行滚，不是翻页；弹回原来那页（到头了、划得不够）不算翻。"""
from __future__ import annotations

import re
from dataclasses import dataclass

from cyber_worker.automation.io.android import scroll_area
from cyber_worker.automation.io.android import ui_tree as ui
from cyber_worker.automation.io.android.ui_tree import Box, Node, Window

_PAGER = re.compile("pager", re.I)
_SCROLLER = re.compile("scrollview|webview", re.I)  # 里面也只有一个撑满的子控件，但内容是连续滚的
_WEB = re.compile("webview", re.I)
FULL = 0.95   # 一页至少占翻页区域这么多
INNER = 0.8   # 套在里面的翻页控件至少有外面这么大，才是同一屏内容（小的是页面里的轮播图）
SAME = 0.6    # 两次读到的字有这么多一样：还是同一页（点赞数、倒计时会变）
_CHANGING = re.compile(r"^[\W\d_]*$")  # 只有数字、符号的不拿来比


@dataclass(frozen=True)
class Page:
    """翻页控件现在停在哪一页：哪个应用的、这一页上的字。"""
    package: str
    vertical: bool
    words: frozenset[str]


def page_at(windows: list[Window], size: tuple[int, int], vertical: bool) -> Page | None:
    """往这个方向划时会翻动的那一页；划的是列表、读不到控件是 None。"""
    area = scroll_area.find(windows, size, vertical)
    if area is None or area.node is None or area.system or not is_pager(area.node, area.box):
        return None
    if vertical and not _PAGER.search(area.node.kind) and in_web(windows, area.node, area.box):
        return None
    package = next((w.package for w in windows if any(n is area.node for n in w.root.walk())), "")
    # 翻页控件常常一层套一层（底部标签、顶部标签、一条条视频）：最里面那层才是正在看的那一页，外面几层的字翻页时不变
    inner = [(n, b) for n, b in area.node.visible(area.box)
             if n.has(ui.SCROLLABLE) and is_pager(n, b) and all(b[i + 2] - b[i] >= INNER * (area.box[i + 2] - area.box[i])
                                                                for i in (0, 1))]
    node, box = inner[-1] if inner else (area.node, area.box)
    words = frozenset(n.label for n, _ in node.visible(box)
                      if n is not node and n.label and not _CHANGING.match(n.label))
    return Page(package, vertical, words)


def is_pager(node: Node, box: Box) -> bool:
    """类名写着翻页的；或者能滚、里面只露出一个撑满的子控件（有的应用用列表做一屏一条）。"""
    if _PAGER.search(node.kind):
        return True
    if _SCROLLER.search(node.kind):
        return False
    shown = [b for c in node.children for m, b in c.visible(box) if m is c]
    return len(shown) == 1 and all(shown[0][i + 2] - shown[0][i] >= FULL * (box[i + 2] - box[i]) for i in (0, 1))


def in_web(windows: list[Window], node: Node, box: Box) -> bool:
    """这块是网页的一部分，或者整块装着一个网页：上下划是连续滚的。"""
    if any(_WEB.search(n.kind) and all(b[i + 2] - b[i] >= INNER * (box[i + 2] - box[i]) for i in (0, 1))
           for n, b in node.visible(box)):
        return True
    return any(_WEB.search(web.kind) and any(n is node for n in web.walk()) for w in windows for web in w.root.walk())


def turned(before: Page, after: Page) -> bool:
    """换了一页：两次读到的字大多不一样。"""
    if (before.package, before.vertical) != (after.package, after.vertical):
        return False
    least = min(len(before.words), len(after.words))
    if not least:
        return before.words != after.words
    return len(before.words & after.words) < SAME * least
