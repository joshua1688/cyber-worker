"""滚动：滚动区域、滚到了哪、像人一样划（缓动、惯性）。"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import suppress

from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.io.mac.ax import (
    rect_within,
)
from cyber_worker.automation.live import Rect
from cyber_worker.automation.observation import scroll_words


def moved(element, was: Rect) -> None:
    """滚完等位置真的变了再往下读：刚滚完马上读，读到的还是滚之前的位置。"""
    deadline = time.monotonic() + REVEAL_WAIT
    while time.monotonic() < deadline and ax.frame_of(element) == was:
        time.sleep(0.03)


def scrollers_of(element) -> list:
    """控件所在的滚动区域，从里到外（网页里的小滚动框外面还有整页）。"""
    out = []
    for _ in range(UP_TO_SCROLLER):
        element = ax.attr(element, "AXParent")
        if element is None:
            break
        if ax.attr(element, "AXRole") == "AXScrollArea":
            out.append(element)
    return out


def area_name(area) -> str:
    """滚动区域叫什么：网页、表格、列表……读不出就叫「这块内容」。"""
    label = str(ax.attr(area, "AXDescription") or ax.attr(area, "AXTitle") or "").strip()
    kids = ax.attr(area, "AXChildren") or []
    kind = next((AREA_NAMES[k] for k in (ax.attr(c, "AXRole") for c in kids) if k in AREA_NAMES), "")
    return kind or label[:12] or "这块内容"


def scroll_place(area) -> str | None:
    """这块滚到了哪（一句话）；读不出来 None。没有竖的滚动条、内容也没比这块高：一屏放得下。"""
    bar = ax.attr(area, "AXVerticalScrollBar")
    value = ax.attr(bar, "AXValue") if bar is not None else None
    if isinstance(value, int | float):
        words = scroll_words(max(0.0, min(1.0, float(value))))
    else:
        box, kids = ax.frame_of(area), ax.attr(area, "AXChildren") or []
        inner = [ax.frame_of(k) for k in kids]
        if box is None or not inner or any(r is None for r in inner):
            return None
        if any(r[3] > box[3] + 4 for r in inner):
            return None  # 内容比这块高、却读不到滚动条：说不准滚到了哪，不说
        words = scroll_words(None, fits=True)
    if ax.attr(area, "AXHorizontalScrollBar") is not None:
        words += "；还能左右滚"
    return "：" + words


def scroller_of(element):
    """控件所在的滚动区域（最近的一层）；不在滚动区域里就是 None。"""
    return next(iter(scrollers_of(element)), None)


GLIDE_FPS = 60  # 平滑滚动每秒几小步


def ease_in_out(t: float) -> float:
    """缓入缓出（easeInOutCubic）：起步慢、中间快、快到了再慢下来，像人用触控板滚。"""
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


FLICK, FLICK_SEC, FLICKS_MAX = 0.7, 0.45, 25  # 每下划多少屏、一下多久、最多划几下（再远每下就划得更远）


GLANCE_MIN, GLANCE_MAX = 0.08, 0.6  # 划完一下扫一眼多久：离得越远越短


SETTLE_MIN, SETTLE_MAX = 0.6, 1.0  # 最后一下慢慢挪过去的用时


def ease_out(t: float) -> float:
    """惯性（easeOutCubic）：一划出去最快，慢慢停住。"""
    return 1 - (1 - t) ** 3


def flick_plan(start: float, end: float, view: float) -> list[tuple[float, float, float, str]]:
    """从 start 滚到 end（点）怎么划：每一下（到哪, 用几秒, 停下扫一眼几秒, 缓动 out / inout）。
    一屏以内一下慢慢挪过去；远的先一下一下划到剩一屏以内，再慢慢挪。"""
    d = end - start
    if not view or abs(d) <= view:
        return [(end, max(SETTLE_MIN, min(SETTLE_MAX, SETTLE_MIN + abs(d) / max(view, 1) * 0.4)), 0.0, "inout")]
    step = max(FLICK * view, (abs(d) - view) / FLICKS_MAX)
    n = int((abs(d) - view) // step) + 1
    glance = max(GLANCE_MIN, min(GLANCE_MAX, GLANCE_MAX * 4 * view / abs(d)))
    sign = 1 if d > 0 else -1
    plan = [(start + sign * step * i, FLICK_SEC, glance, "out") for i in range(1, n + 1)]
    return [*plan, (end, SETTLE_MIN, 0.0, "inout")]


def set_bar(bar, value: float) -> bool:
    return ax.AX.AXUIElementSetAttributeValue(bar, "AXValue", max(0.0, min(1.0, value))) == 0


def glide_bar(bar, end: float, span: float, view: float = 0.0, on_flick: Callable[[], None] | None = None) -> bool:
    """把滚动条像人一样挪到 end（0–1）：按 flick_plan 一下一下划。span = 能滚的总长（点），view = 看得见的高度。
    设不了返回 False。"""
    now = ax.attr(bar, "AXValue")
    end = max(0.0, min(1.0, float(end)))
    if not isinstance(now, int | float) or span <= 0:
        return set_bar(bar, end)
    at = float(now) * span
    for to, seconds, pause, ease in flick_plan(at, end * span, view):
        if on_flick is not None:  # 每划一下：直播、录像里响一声滚轮
            with suppress(Exception):
                on_flick()
        curve = ease_out if ease == "out" else ease_in_out
        n = max(2, round(seconds * GLIDE_FPS))
        for i in range(1, n + 1):
            if not set_bar(bar, (at + (to - at) * curve(i / n)) / span):
                return False
            time.sleep(1 / GLIDE_FPS)
        at = to
        if pause:
            time.sleep(pause)
    return True


def span_of(scroller) -> float:
    """滚动区域里内容能滚的总长（点）：里面最高的那块减去看得见的高度。读不到给 0。"""
    view = ax.frame_of(scroller)
    inner = [r for c in ax.attr(scroller, "AXChildren") or [] if (r := ax.frame_of(c)) is not None]
    if view is None or not inner:
        return 0.0
    return max(0.0, max(r[3] for r in inner) - view[3])


def in_view(rect: Rect, element) -> bool:
    """在每一层滚动区域里都看得见。比画面还高的，只要露出一部分就算（整个放不下）。"""
    for scroller in scrollers_of(element):
        view = ax.frame_of(scroller)
        if view is None:
            continue
        if rect[3] > view[3]:
            if rect[1] + rect[3] <= view[1] or rect[1] >= view[1] + view[3]:
                return False
        elif not rect_within(rect, view):
            return False
    return True


REVEAL_WAIT = 0.6  # 滚到看得见以后最多等这么久画面停下
REVEAL_START = 0.25  # 过了这么久还没动，就是本来就露着


UP_TO_SCROLLER = 40  # 从控件往外找它所在的滚动区域最多找几层


AREA_NAMES = {"AXWebArea": "网页", "AXTable": "表格", "AXOutline": "列表", "AXList": "列表", "AXTextArea": "文字"}
