"""滚动：按屏滚、滚到某个位置、滚到头、把控件滚进画面"""

from __future__ import annotations

import time
from collections.abc import Callable

import Quartz

from cyber_worker.flow.io.mac import ax
from cyber_worker.flow.io.mac.ax import (
    _Spot,
)
from cyber_worker.flow.io.mac.scrolling import (
    REVEAL_WAIT,
    _glide_bar,
    _in_view,
    _scroller_of,
    _span_of,
)
from cyber_worker.flow.live import Rect

# 像人用触控板刷长帖子：远的一下一下划（每下大半屏，有惯性，停住扫一眼再划），近了最后一下慢慢挪到画面中间
FLICK_TICKS = 3  # 划一下滚轮响几格


PAGE_KEYS = {"down": "PageDown", "up": "PageUp"}


EDGE_KEYS = {"down": "End", "up": "Home"}  # 滚动条设不了时，一下到底 / 到顶的键


EDGE_ROUNDS = 5  # 滚到底以后又加载出新内容：最多再到底这么多次


EDGE_SETTLE = 0.8  # 滚到底以后等这么久看有没有加载出新内容


class ScrollMixin:
    """MacApp 的一部分（mixin）：滚动：按屏滚、滚到某个位置、滚到头、把控件滚进画面"""

    def reveal(self, ref: str) -> None:
        """动手前先把它滚进画面（像 Playwright 那样）：列给模型的控件也有画面外的，不滚的话
        按下去你看不见，按坐标点的退路也点不着。已经整个看得见就不动；滚动由系统做，会把它放到中间。"""
        element = self._seen.get(ref)
        rect = ax._rect(element) if element is not None else None
        if rect is None or isinstance(element, _Spot) or _in_view(rect, element):  # 截图上认出来的本来就在画面上
            return
        if self._glide_into_view(element, rect, self._flicked):
            return
        if ax.AX.AXUIElementPerformAction(element, "AXScrollToVisible") != 0:
            return
        deadline = time.monotonic() + REVEAL_WAIT
        last = rect
        while time.monotonic() < deadline:  # 平滑滚动要一会儿：位置停下再动手
            time.sleep(0.05)
            now = ax._rect(element)
            if now is None or (now == last and now != rect):
                return
            last = now

    def _flicked(self) -> None:
        """像人一样划了一下：一声滚轮。"""
        self._op("scroll", {"dy": FLICK_TICKS})

    @staticmethod
    def _glide_into_view(element, rect: Rect, on_flick: Callable[[], None] | None = None) -> bool:
        """像人一样平滑地把它滚到画面中间（只管最近一层竖着滚的区域）。算不出位置返回 False（退回系统的一下跳过去）。"""
        scroller = _scroller_of(element)
        bar = ax._attr(scroller, "AXVerticalScrollBar") if scroller is not None else None
        view = ax._rect(scroller) if scroller is not None else None
        now = ax._attr(bar, "AXValue") if bar is not None else None
        span = _span_of(scroller) if scroller is not None else 0.0
        if view is None or not isinstance(now, int | float) or span <= 0:
            return False
        top = float(now) * span + (rect[1] - view[1])  # 它在整段内容里离顶上多远
        want = (top - (view[3] - min(rect[3], view[3])) / 2) / span  # 放到画面中间
        if not _glide_bar(bar, want, span, view[3], on_flick):
            return False
        return _in_view(ax._rect(element) or rect, element)

    def scroll_fraction(self, direction: str = "down", ref: str | None = None) -> float | None:
        """滚动条现在在哪（0 开头、1 结尾）：读到哪了、还要多久按它算。没有滚动条是 None。"""
        bar = self._bar(direction, ref)
        value = ax._attr(bar, "AXValue") if bar is not None else None
        return max(0.0, min(1.0, float(value))) if isinstance(value, int | float) else None

    def scroll(self, direction: str, amount: int = 5, ref: str | None = None) -> None:
        """后台窗口不理滚轮，翻页键却能收到：先翻一屏，不行再滚轮；都不行就记下，模型再要才到前台。"""
        dy = {"up": amount, "down": -amount}.get(direction, 0)
        dx = {"left": amount, "right": -amount}.get(direction, 0)

        def wheel() -> None:  # 没说滚哪块：对着内容滚（指针下面是哪块就滚哪块，网页里的小滚动框也是）
            self.scroll_at(*(self._center(ref) if ref else self._content_point()), dy, dx)

        again = self._unsure == f"滚动 {direction}"
        self._unsure = None
        if ref:
            self._focus_on(ref)
        if again:  # 模型看过画面还要滚：可能真的只有到前台才行
            self._while_front(wheel)
            return
        before = self._view()  # 看画面上露出来的变没变：整页的字滚了也不变
        key = PAGE_KEYS.get(direction)
        if key:
            self._post_key(key)
            if self._changed(before, self._view):
                return
        wheel()
        if not self._changed(before, self._view):  # 也可能已经到头了
            self._unsure = f"滚动 {direction}"

    def scroll_to(self, direction: str, where: float, ref: str | None = None) -> bool:
        """滚到整段内容的某个位置（0 开头、1 结尾，像拖滚动条）：模型按顺序估出要的在哪，一下过去。
        direction 只用来分竖着还是横着。设不了滚动条返回 False。"""
        bar = self._bar(direction, ref)
        if bar is None:
            return False
        scroller = ax._attr(bar, "AXParent")
        view = ax._rect(scroller) if scroller is not None else None
        return _glide_bar(bar, where, _span_of(scroller), view[3] if view else 0.0, self._flicked)

    def _bar(self, direction: str, ref: str | None):
        """要滚的那块内容的滚动条：给了编号就是它所在的那块，没给就是网页。"""
        element = self._seen.get(ref) if ref else None
        scroller = _scroller_of(element) if element is not None else None
        if scroller is None:
            page = self._page()
            scroller = _scroller_of(page) if page is not None else None
        horizontal = direction in ("left", "right")
        return ax._attr(scroller, "AXHorizontalScrollBar" if horizontal else "AXVerticalScrollBar") if scroller else None

    def scroll_edge(self, direction: str, ref: str | None = None, moved: Callable[[], None] | None = None) -> bool:
        """一下滚到这个方向的尽头（像 End / Home 键）：最新的在最下面时不用一屏一屏翻。
        滚到底又加载出新内容的（网页常见），接着到底，直到不再变长。返回是不是真到头了。"""
        far = 1.0 if direction in ("down", "right") else 0.0
        bar = self._bar(direction, ref)
        if bar is None:  # 没有能直接设的滚动条：按 End / Home
            key = EDGE_KEYS.get(direction)
            if key is None:
                self.scroll(direction, 50, ref)
                return False
            if ref:
                self._focus_on(ref)
            self._post_key(key)
            if moved:
                moved()
            time.sleep(EDGE_SETTLE)
            return False
        inner = next(iter(ax._attr(ax._attr(bar, "AXParent"), "AXChildren") or []), None)
        for _ in range(EDGE_ROUNDS):
            size = ax._rect(inner) if inner is not None else None
            if ax.AX.AXUIElementSetAttributeValue(bar, "AXValue", far) != 0:
                return False
            if moved:  # 一跳过去就算滚了（出声、光标跟上），再等有没有加载出新内容
                moved()
                moved = None
            time.sleep(EDGE_SETTLE)
            if inner is None or ax._rect(inner) == size:  # 内容没变长：真到头了（往上翻聊天记录也会在上面加载出更早的）
                return True
        return False  # 一直在加载新内容：没到真正的底

    def scroll_at(self, x: float, y: float, dy: int, dx: int = 0) -> None:
        """在 (x, y) 滚滚轮，只发给这个程序：和点、拖一样走按窗口发送（网页内容在后台也收得到）；不行再用公开接口。"""
        g = self._gesture_at(x, y)
        if g is not None:
            g.focus()
            g.wheel((x, y), dy, dx)
            return
        event = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, dy, dx)
        Quartz.CGEventSetLocation(event, (x, y))
        Quartz.CGEventPostToPid(self._pid, event)
