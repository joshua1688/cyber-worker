"""手指该在哪块里划：控件树里真正能往这个方向滚的那块（和 UiAutomator 的 UiScrollable 一样，只在可滚动控件露出来的范围里划）。

盖在上面的面板（评论区、底部弹层）优先于它下面的页面；键盘、状态栏、导航条挡住的部分去掉。
找不到返回 None，调用方按整个画面划。坐标是设备当前方向的像素。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import pairwise

from cyber_worker.automation.io.android import ui_tree as ui
from cyber_worker.automation.io.android.ui_tree import Box, Node, Window

MIN_ALONG = 0.15                  # 顺着划的方向至少占画面这么多，更小的不是主要内容
MIN_WIDTH, MIN_HEIGHT = 0.3, 0.05  # 竖着滚的至少这么宽；横着滚的一排可以很矮
FULL_WIDTH = 0.8                  # 列表至少占外面那层这么宽，才算它下半截的主要内容
COVERED = 0.2                     # 被后画的另一块滚动区域盖住这么多：它在弹层下面
_SIDEWAYS = re.compile("horizontal", re.I)
_PAGES = re.compile("pager", re.I)  # 左右翻的几页：它的往前往后是换页
_UPRIGHT = re.compile("vertical|^ScrollView$|^NestedScrollView$|^ListView$", re.I)


@dataclass(frozen=True)
class ScrollArea:
    box: Box
    avoid: tuple[Box, ...] = ()  # 里面不该起手的：输入框、进度条、同方向的小滚动区域
    start: Box | None = None     # 从这块里起手：上面是会收起的视频、封面，下面的列表才带得动整页
    system: bool = False         # 系统界面（锁屏、通知面板）里的
    node: Node | None = field(default=None, compare=False)  # 能滚的那个控件


def find(windows: list[Window], size: tuple[int, int], vertical: bool,
         at: tuple[float, float] | None = None) -> ScrollArea | None:
    """最上面那个窗口里能往这个方向滚的主要区域；at：要包含这一点的最里面那块。"""
    screen: Box = (0, 0, *size)
    for w in windows:  # 从最上面的窗口往下
        if w.type == ui.ACCESSIBILITY_OVERLAY:
            continue
        if w.type == ui.INPUT_METHOD or ui.is_bar(w, size):
            screen = _without(screen, w.box)
            continue
        if (found := _in_window(w, _clip(screen, w.box), size, vertical, at)) is not None:
            return found
        if _area(_clip(screen, w.box)) > _area(screen) / 2:  # 它盖住了大半个画面：下面的窗口划不到
            return None
    return None


def ended(windows: list[Window], size: tuple[int, int], direction: str) -> bool:
    """主要内容已经在这一头（up 顶上、down 底下）。没报、拿不准是 False。"""
    more = left(windows, size)
    return more is not None and not more[0 if direction == "up" else 1]


def left(windows: list[Window], size: tuple[int, int]) -> tuple[bool, bool] | None:
    """主要内容 (上面还有没有, 下面还有没有)：按控件自己报的还能不能滚算。没报是 None。"""
    area = find(windows, size, True)
    if area is None or area.node is None:
        return None
    wide = area.box[2] - area.box[0]
    layers = [n for n in area.node.walk() if n.has(ui.SCROLLABLE) and axis_of(n) is not False and not _PAGES.search(n.kind)
              and n.box[2] - n.box[0] >= FULL_WIDTH * wide and _area(_clip(n.box, area.box)) >= _area(area.box) / 4]
    back, on = ui.SCROLL_UP | ui.BACKWARD, ui.SCROLL_DOWN | ui.FORWARD
    if not any(n.has(back | on) for n in layers):
        return None
    return any(n.has(back) for n in layers), any(n.has(on) for n in layers)


def axis_of(node: Node) -> bool | None:
    """竖着滚 True、横着滚 False、看不出 None：先信控件自己报的，再看类名，再看里面的东西怎么排。"""
    up, side = node.has(ui.SCROLL_UP | ui.SCROLL_DOWN), node.has(ui.SCROLL_LEFT | ui.SCROLL_RIGHT)
    if up != side:
        return up
    if _SIDEWAYS.search(node.kind):
        return False
    if _UPRIGHT.search(node.kind):
        return True
    boxes = [c.box for c in node.children if _area(c.box) > 0]
    if any(b[1] >= a[3] - 1 or a[1] >= b[3] - 1 for a, b in pairwise(boxes)):
        return True  # 有上下排的（网格也算：一行行往下）
    if any(b[0] >= a[2] - 1 or a[0] >= b[2] - 1 for a, b in pairwise(boxes)):
        return False
    return None


def _in_window(w: Window, view: Box, size: tuple[int, int], vertical: bool,
               at: tuple[float, float] | None) -> ScrollArea | None:
    seen = list(w.root.visible(view))  # 按画的先后，后面的盖着前面的
    scrolling = [(n, b) for n, b in seen if n.has(ui.SCROLLABLE)]
    along, cross = (1, 0) if vertical else (0, 1)

    def fits(n: Node, b: Box) -> bool:
        return (axis_of(n) in (vertical, None) and b[along + 2] - b[along] >= size[along] * MIN_ALONG
                and b[cross + 2] - b[cross] >= size[cross] * (MIN_WIDTH if vertical else MIN_HEIGHT))

    def under(i: int) -> bool:
        n, b = scrolling[i]
        inside = {id(c) for c in n.walk()}
        return any(id(m) not in inside and _area(_clip(b, c)) > COVERED * _area(b) for m, c in scrolling[i + 1:])

    hit = [(n, b) for i, (n, b) in enumerate(scrolling) if fits(n, b) and not under(i)]
    if at is not None:
        hit = [(n, b) for n, b in hit if ui.contains(b, *at)][-1:]
    if not hit:
        return None
    node, box = max(hit, key=lambda nb: (axis_of(nb[0]) is not None, _area(nb[1])))
    inner = {id(c) for c in node.walk()} - {id(node)}
    avoid = tuple(b for n, b in seen if n.has(ui.EDITABLE | ui.SLIDER)
                  or (id(n) in inner and n.has(ui.SCROLLABLE) and axis_of(n) is vertical
                      and _area(b) < _area(box) / 2))
    # 会收起的标题（collapsing toolbar）：外面那层上半截是视频、封面，下面的列表一直到底。手指在列表上划，整页先往上收，再滚列表；
    # 在视频上划是调进度、亮度，带不动
    lower = next((b for n, b in reversed(seen) if id(n) in inner and n.has(ui.SCROLLABLE) and axis_of(n) is not False
                  and b[2] - b[0] >= FULL_WIDTH * (box[2] - box[0]) and b[3] >= box[3] - 2 and b[1] > box[1] + 2),
                 None) if vertical else None
    if lower is not None:
        avoid = (*(b for b in avoid if b != lower), (box[0], box[1], box[2], lower[1]))
    return ScrollArea(box, avoid, lower, w.type == ui.SYSTEM, node)


def _area(b: Box) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _clip(a: Box, b: Box) -> Box:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _without(view: Box, cover: Box) -> Box:
    """去掉贴着一边的条（状态栏、导航条、键盘），留下剩得最多的那一块。"""
    if _area(_clip(view, cover)) <= 0:
        return view
    x0, y0, x1, y1 = view
    return max(((x0, y0, x1, min(y1, cover[1])), (x0, max(y0, cover[3]), x1, y1),
                (x0, y0, min(x1, cover[0]), y1), (max(x0, cover[2]), y0, x1, y1)), key=_area)
