"""设备上正在看的那个竖着滚的列表：控件树里它的每个子控件是一行。坐标是设备像素。"""
from __future__ import annotations

from cyber_worker.automation.feed.listing import Leaf, Listing, Rect, Row
from cyber_worker.automation.io.android import res_names, scroll_area
from cyber_worker.automation.io.android import ui_tree as ui
from cyber_worker.automation.io.android.ui_tree import Box, Node, Window

PIC_WIDE, PIC_HIGH = 0.15, 0.06  # 占列表宽、屏幕高这么多的图才是配图（再小是头像、图标）
EDGE = 2
LIST_WIDE = 0.5  # 列表至少占屏幕这么宽


def _xywh(b: Box) -> Rect:
    return b[0], b[1], b[2] - b[0], b[3] - b[1]


def _clip(a: Box, b: Box) -> Box:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _high(b: Box) -> float:
    return b[3] - b[1]


def _shown(b: Box) -> bool:
    return b[2] - b[0] > 1 and b[3] - b[1] > 1


def _text(node: Node) -> str:
    """这段字；光是一个数的按用途写明（「赞 19」「8 条评论」），别的计数（分享、收藏）不要。"""
    label = node.label.replace("​", "").strip()
    if res_names.COUNT.fullmatch(label):
        use = res_names.purpose(node.res_id)
        return {"": label, "点赞": f"赞 {label}", "评论": f"{label} 条评论", "回复": f"{label} 条回复"}.get(use, "")
    return label


def _leaves(node: Node, view: Box, size: tuple[int, int], leaves: list[Leaf], pics: list[Rect]) -> None:
    box = _clip(node.box, view)
    if not _shown(box):
        return
    wide, high = box[2] - box[0], box[3] - box[1]
    if "Image" in node.kind and not node.children and wide >= PIC_WIDE * (view[2] - view[0]) and high >= PIC_HIGH * size[1] \
            and box[1] > view[1] + EDGE and box[3] < view[3] - EDGE:
        pics.append(_xywh(box))
    if text := _text(node):
        leaves.append(Leaf(text, _xywh(box)))
        return  # 写了名字的一整块（视频卡片）：里面的字已经在名字里
    for child in node.children:
        _leaves(child, view, size, leaves, pics)


def find(windows: list[Window], size: tuple[int, int]) -> Listing | None:
    """没有列表、列表里分不出几行的是 None。"""
    area = scroll_area.find(windows, size, vertical=True)
    if area is None:
        return None
    if area.node is None:
        return None
    # 外面常套着一层会收起标题、视频的滚动区：要的是里面那层列表；叠着几层（底部弹层）时取最后画的
    lists = [(n, b) for n, b in area.node.visible(area.box) if n.has(ui.SCROLLABLE) and scroll_area.axis_of(n) is not False
             and n is not area.node and b[2] - b[0] >= LIST_WIDE * size[0]]
    most = max((_high(b) for _n, b in lists), default=0)
    node, view = next(((n, b) for n, b in reversed(lists) if _high(b) >= most / 2), (area.node, area.box))
    inner = node
    while len(inner.children) == 1 and not inner.label:
        inner = inner.children[0]
    rows: list[Row] = []
    for child in inner.children:
        leaves: list[Leaf] = []
        pics: list[Rect] = []
        _leaves(child, view, size, leaves, pics)
        box = _clip(child.box, view)
        if leaves and _shown(box):
            rows.append(Row(leaves, _xywh(box), box[1] <= view[1] + EDGE, box[3] >= view[3] - EDGE, pics))
    if not rows:
        return None
    rows.sort(key=lambda r: r.box[1])
    within = {id(n) for n in node.walk()}
    outside = frozenset(n.label for w in windows if not ui.is_bar(w, size) and w.type != ui.INPUT_METHOD
                        for n, _b in w.root.visible((0, 0, *size)) if n.label and id(n) not in within)
    return Listing(rows, _xywh(view), outside, _xywh(area.box))
