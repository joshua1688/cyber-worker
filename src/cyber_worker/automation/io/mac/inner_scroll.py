"""网页里自己带滚动的小框（overflow: auto 的条款、清单）：控件树里没有滚动区，也没有滚动条。

看得出来的是：框里滚出去的行还报着位置，那个位置上显示的却是别的东西（命中测试 hit test）。
紧挨着它们、真看得见的那一行就在小框里，滚轮对着它滚。
"""
from __future__ import annotations

from typing import Any

from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.live import Rect

SLACK = 2.0       # 上下差这么多点以内算同一行
WHEEL_FAR = 2000  # 一下滚到头用的格数
ROWS_MAX = 150    # 最多看画面里的这么多行
PARENTS_MAX = 6   # 往外找几层
HIT_X = 30.0      # 点在一行字的开头这么远处

Row = tuple[Any, Rect]


def runs(rows: list[Row]) -> list[list[Row]]:
    """按页面顺序从上往下排着的一段段：往回跳就是另一段（小框下面的内容、旁边一栏）。"""
    out: list[list[Row]] = []
    for row in rows:
        if out and row[1][1] >= out[-1][-1][1][1] - SLACK:
            out[-1].append(row)
        else:
            out.append([row])
    return out


def edge_row(shown: list[bool]) -> int | None:
    """一段里哪一行在小框里：先露着、后被挡住的取露着的最后一行，先挡住、后露着的取露着的第一行；没有挡住的是 None。"""
    if False not in shown or True not in shown:
        return None
    hidden = shown.index(False)
    if hidden:
        return hidden - 1
    return shown.index(True)


def rows_of(page) -> list[Row]:
    texts = ax.walk(page, lambda e: ax.attr(e, "AXRole") == "AXStaticText")
    return [(e, r) for e in texts if (r := ax.frame_of(e)) is not None and r[2] > 0 and r[3] > 0]


def _spot(rect: Rect) -> tuple[float, float]:
    return rect[0] + min(rect[2] / 2, HIT_X), rect[1] + rect[3] / 2


def _shows(app, element, rect: Rect) -> bool:
    err, found = ax.AX.AXUIElementCopyElementAtPosition(app, *_spot(rect), None)
    return not err and found == element


def covered(element, rect: Rect) -> bool:
    """它报着位置，那里显示的却是别的东西（藏在小框没露出来的那截里）：照着点会点到别的上面。"""
    err, pid = ax.AX.AXUIElementGetPid(element, None)
    if err:
        return False
    err, found = ax.AX.AXUIElementCopyElementAtPosition(ax.AX.AXUIElementCreateApplication(pid), *_spot(rect), None)
    if err:
        return False
    for _ in range(PARENTS_MAX):  # 点到的是它自己，或者它里面的字
        if found is None:
            break
        if found == element:
            return False
        found = ax.attr(found, "AXParent")
    return True


def point(page, element=None) -> tuple[float, float] | None:
    """滚轮该对着哪：element 在哪个小框里就是那个框，没给就是页面上唯一的小框；没有、有好几个都是 None。"""
    view = ax.frame_of(page)
    err, pid = ax.AX.AXUIElementGetPid(page, None)
    if view is None or err:
        return None
    app, spots, left = ax.AX.AXUIElementCreateApplication(pid), [], ROWS_MAX
    for run in runs(rows_of(page)):
        if element is not None and all(e != element for e, _ in run):
            continue
        near = [(e, r) for e, r in run if view[1] <= _spot(r)[1] <= view[1] + view[3]][:left]
        left -= len(near)
        at = edge_row([_shows(app, e, r) for e, r in near])
        if at is not None:
            spots.append(_spot(near[at][1]))
    return spots[0] if len(spots) == 1 else None
