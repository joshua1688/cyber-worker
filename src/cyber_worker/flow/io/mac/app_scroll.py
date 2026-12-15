"""滚动：按屏滚、滚到某个位置、滚到头、把控件滚进画面"""

from __future__ import annotations

import time
from collections.abc import Callable

import Quartz

from cyber_worker.flow.io.mac import ax
from cyber_worker.flow.io.mac.app_touch import PAGE as TOUCH_PAGE
from cyber_worker.flow.io.mac.ax import (
    Spot,
)
from cyber_worker.flow.io.mac.scrolling import (
    REVEAL_WAIT,
    glide_bar,
    in_view,
    scroller_of,
    span_of,
)
from cyber_worker.flow.live import LiveError, Rect
from cyber_worker.flow.vision.longshot import MIN_NEW, SAME_ROW, Long, gray

# 像人用触控板刷长帖子：远的一下一下划（每下大半屏，有惯性，停住扫一眼再划），近了最后一下慢慢挪到画面中间
FLICK_TICKS = 3  # 划一下滚轮响几格


PAGE_KEYS = {"down": "PageDown", "up": "PageUp"}


EDGE_KEYS = {"down": "End", "up": "Home"}  # 滚动条设不了时，一下到底 / 到顶的键


EDGE_ROUNDS = 5  # 滚到底以后又加载出新内容：最多再到底这么多次


EDGE_SETTLE = 0.8  # 滚到底以后等这么久看有没有加载出新内容


FLICK_EVENTS, FLICK_SECONDS = 10, 0.25  # 按距离滚的一下：拆成这么多个像素滚轮事件、这么久发完，先快后慢像触控板的惯性


LINE_POINTS = 12  # 按行滚时一行大约多少点（只用来把距离换成行数，读长内容时按实际量到的再修正）


SHOW_WAIT = 0.35  # 滚完等这么久再截图比，看动没动


SCROLL_WAYS: dict[str, tuple[bool, bool]] = {}  # 程序 → (要到前台, 按行)：后台滚不动的（微信）试出一次就记住
TRY_WAYS = ((False, False), (True, False), (True, True))  # 先后台按像素，不动再到前台按像素，再到前台按行


MOVED_ROWS = 0.6  # 接不上时：这么多行都变了才算滚了（在播的视频、动图只占一部分行）


PAGE_SHARE = 0.8
EDGE_SCREENS = 3  # 截图认出来的画面一下滚到头：每下划这么多屏
EDGE_SWIPES = 30  # 最多划这么多下  # 截图认出来的画面按屏滚：一下滚看得见的这么多


def scrolled_between(before, after) -> bool:
    """两张截图之间内容滚过去没有：拼得上就看挪了多少；拼不上（滚过头）看是不是大半行都变了。在播的视频不算滚。"""
    for down in (True, False):
        long = Long(down=down)
        long.add(before)
        long.add(after)
        if long.shift is not None:
            return long.shift >= MIN_NEW
    a, b = gray(before), gray(after)
    return bool((abs(a - b).mean(axis=1) > SAME_ROW).mean() > MOVED_ROWS)


class ScrollMixin:
    """MacApp 的一部分（mixin）：滚动：按屏滚、滚到某个位置、滚到头、把控件滚进画面"""

    scroll_moved: bool | None = None  # 上一次 scroll 按截图看滚没滚动（截图认出来的画面才有，别的是 None）

    def reveal(self, ref: str) -> None:
        """动手前先把它滚进画面（像 Playwright 那样）：列给模型的控件也有画面外的，不滚的话
        按下去你看不见，按坐标点的退路也点不着。已经整个看得见就不动；滚动由系统做，会把它放到中间。"""
        element = self._seen.get(ref)
        rect = ax.frame_of(element) if element is not None else None
        if rect is None or isinstance(element, Spot) or in_view(rect, element):  # 截图上认出来的本来就在画面上
            return
        if self._glide_into_view(element, rect, self._flicked):
            return
        if ax.AX.AXUIElementPerformAction(element, "AXScrollToVisible") != 0:
            return
        deadline = time.monotonic() + REVEAL_WAIT
        last = rect
        while time.monotonic() < deadline:  # 平滑滚动要一会儿：位置停下再动手
            time.sleep(0.05)
            now = ax.frame_of(element)
            if now is None or (now == last and now != rect):
                return
            last = now

    def _flicked(self) -> None:
        """像人一样划了一下：一声滚轮。"""
        self._op("scroll", {"dy": FLICK_TICKS})

    @staticmethod
    def _glide_into_view(element, rect: Rect, on_flick: Callable[[], None] | None = None) -> bool:
        """像人一样平滑地把它滚到画面中间（只管最近一层竖着滚的区域）。算不出位置返回 False（退回系统的一下跳过去）。"""
        scroller = scroller_of(element)
        bar = ax.attr(scroller, "AXVerticalScrollBar") if scroller is not None else None
        view = ax.frame_of(scroller) if scroller is not None else None
        now = ax.attr(bar, "AXValue") if bar is not None else None
        span = span_of(scroller) if scroller is not None else 0.0
        if view is None or not isinstance(now, int | float) or span <= 0:
            return False
        top = float(now) * span + (rect[1] - view[1])  # 它在整段内容里离顶上多远
        want = (top - (view[3] - min(rect[3], view[3])) / 2) / span  # 放到画面中间
        if not glide_bar(bar, want, span, view[3], on_flick):
            return False
        return in_view(ax.frame_of(element) or rect, element)

    def scroll_fraction(self, direction: str = "down", ref: str | None = None) -> float | None:
        """滚动条现在在哪（0 开头、1 结尾）：读到哪了、还要多久按它算。没有滚动条是 None。"""
        bar = self._bar(direction, ref)
        value = ax.attr(bar, "AXValue") if bar is not None else None
        return max(0.0, min(1.0, float(value))) if isinstance(value, int | float) else None

    def scroll(self, direction: str, amount: int = 5, ref: str | None = None) -> None:
        """后台窗口不理滚轮，翻页键却能收到：先翻一屏，不行再滚轮；都不行就记下，模型再要才到前台。
        试出来只有到前台才滚得动的程序（SCROLL_WAYS），直接到前台滚，不再白试。"""
        dy = {"up": amount, "down": -amount}.get(direction, 0)
        dx = {"left": amount, "right": -amount}.get(direction, 0)

        def wheel() -> None:  # 没说滚哪块：对着内容滚（指针下面是哪块就滚哪块，网页里的小滚动框也是）
            self.scroll_at(*(self._center(ref) if ref else self._content_point()), dy, dx)

        again = self._unsure == f"滚动 {direction}"
        self._unsure = None
        self.scroll_moved = None
        if self.touch():  # 触屏：手指划，不发滚轮、翻页键
            shot = self._shot()
            win = ax.frame_of(self._win) if self._win is not None else None
            span = (win[3] if dy else win[2]) if win else 0.0
            far = span * TOUCH_PAGE * min(1.0, amount / 5)
            self.swipe(direction, far, ref, fling=True)
            self.scroll_moved = self._shown_change(shot)
            if self.scroll_moved is False:  # 快甩没反应（有的页面不认甩、只认拖）：换成手指按住慢慢拖过去
                self.swipe(direction, far, ref, fling=False)
                self.scroll_moved = self._shown_change(shot)
            return
        if dy and not dx and self.from_picture():  # 截图认出来的画面（微信）：翻页键、几格滚轮常常不动，按看得见的高度划一下
            shot = self._shot()
            self.scroll_by(direction, self.view_height(ref) * PAGE_SHARE * min(1.0, amount / 5), ref)
            self.scroll_moved = self._shown_change(shot)
            return
        if ref:
            self._focus_on(ref)
        known = SCROLL_WAYS.get(self._bundle()) if self._bundle() else None
        if known is not None and known[0]:
            self._while_front(wheel)
            return
        if again:  # 模型看过画面还要滚：可能真的只有到前台才行
            shot = self._shot()
            self._while_front(wheel)
            if self._shown_change(shot) and self._bundle():
                SCROLL_WAYS[self._bundle()] = (True, True)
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

    def view_rect(self, ref: str | None = None) -> Rect | None:
        """要滚的那块在屏上的范围（点）：有滚动区域按它，没有按窗口。滚到某一条时按它的顶对齐。"""
        bar = self._bar("down", ref)
        area = ax.frame_of(ax.attr(bar, "AXParent")) if bar is not None else None
        if area is None:
            area = ax.frame_of(self._win) if self._win is not None else None
        return area

    def view_height(self, ref: str | None = None) -> float:
        """要滚的那块看得见多高（点）：有滚动区域按它，没有按窗口。"""
        area = self.view_rect(ref)
        return float(area[3]) if area else 0.0

    def scroll_by(self, direction: str, points: float, ref: str | None = None) -> None:
        """按距离滚（点）：一下划过去，先快后慢。读长内容时按看得见的高度定滚多远，不是固定几格。
        先在后台按像素滚；画面没动就到前台再滚（有的程序后台不理滚轮，比如微信），能滚的办法按程序记住。"""
        sign = {"up": 1, "down": -1}.get(direction, 0)
        total = round(points)
        if not sign or total <= 0:
            return
        at = self._center(ref) if ref else self._content_point()
        self._op("scroll", {"dy": FLICK_TICKS if sign < 0 else -FLICK_TICKS})
        if self.touch():
            self.swipe(direction, total, ref)
            return
        bundle = self._bundle()
        known = SCROLL_WAYS.get(bundle) if bundle else None
        for front, lines in ((known,) if known is not None else TRY_WAYS):
            shot = None if known is not None else self._shot()

            def flick(lines: bool = lines) -> None:
                self._flick(at, sign, total, lines)

            if front:
                self._while_front(flick)
            else:
                flick()
            if known is not None:
                return
            if self._shown_change(shot):
                if bundle:  # 说不出是哪个程序就不记
                    SCROLL_WAYS[bundle] = (front, lines)
                return

    def _flick(self, at: tuple[float, float], sign: int, total: int, lines: bool) -> None:
        """一下划过去：拆成几个滚轮事件，先快后慢。lines=True 按行（有的程序不认像素滚轮）。"""
        g = self._gesture_at(*at)
        if g is not None:
            g.focus()
        amount = max(1, round(total / LINE_POINTS)) if lines else total
        events = min(FLICK_EVENTS, amount)
        done = 0
        for i in range(1, events + 1):
            want = round(amount * (1 - (1 - i / events) ** 2))  # 先快后慢
            part, done = want - done, want
            if part <= 0:
                continue
            if g is not None:
                g.wheel(at, sign * part, pixels=not lines)
            else:
                unit = Quartz.kCGScrollEventUnitLine if lines else Quartz.kCGScrollEventUnitPixel
                event = Quartz.CGEventCreateScrollWheelEvent(None, unit, 2, sign * part, 0)
                Quartz.CGEventSetLocation(event, at)
                Quartz.CGEventPostToPid(self._pid, event)
            time.sleep(FLICK_SECONDS / events)

    def _bundle(self) -> str:
        return str(self._now.get("bundle") or "")

    def _shot(self):
        """窗口现在的样子（比滚没滚动用）：截不到是 None。"""
        try:
            return self.capture()
        except LiveError:
            return None

    def _shown_change(self, before) -> bool:
        """滚完画面变没变（按截图比：读不到控件的程序也看得出）。没有之前的截图就当变了，不白试别的办法。"""
        if before is None:
            return True
        time.sleep(SHOW_WAIT)
        after = self._shot()
        if after is None or after.shape != before.shape:
            return True
        return scrolled_between(before, after)

    def scroll_to(self, direction: str, where: float, ref: str | None = None) -> bool:
        """滚到整段内容的某个位置（0 开头、1 结尾，像拖滚动条）：模型按顺序估出要的在哪，一下过去。
        direction 只用来分竖着还是横着。设不了滚动条返回 False。"""
        bar = self._bar(direction, ref)
        if bar is None:
            return False
        scroller = ax.attr(bar, "AXParent")
        view = ax.frame_of(scroller) if scroller is not None else None
        return glide_bar(bar, where, span_of(scroller), view[3] if view else 0.0, self._flicked)

    def _bar(self, direction: str, ref: str | None):
        """要滚的那块内容的滚动条：给了编号就是它所在的那块，没给就是网页。"""
        element = self._seen.get(ref) if ref else None
        scroller = scroller_of(element) if element is not None else None
        if scroller is None:
            page = self._page()
            scroller = scroller_of(page) if page is not None else None
        horizontal = direction in ("left", "right")
        return ax.attr(scroller, "AXHorizontalScrollBar" if horizontal else "AXVerticalScrollBar") if scroller else None

    def scroll_edge(self, direction: str, ref: str | None = None, moved: Callable[[], None] | None = None) -> bool:
        """一下滚到这个方向的尽头（像 End / Home 键）：最新的在最下面时不用一屏一屏翻。
        滚到底又加载出新内容的（网页常见），接着到底，直到不再变长。返回是不是真到头了。"""
        self.scroll_moved = None
        # 截图认出来的画面（微信）、触屏：没有滚动条、不理 Home / End，
        if direction in ("up", "down") and (self.from_picture() or self.touch()):
            return self._swipe_to_edge(direction, ref, moved)     # 一下下快划，划到画面不再变才算到头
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
        inner = next(iter(ax.attr(ax.attr(bar, "AXParent"), "AXChildren") or []), None)
        for _ in range(EDGE_ROUNDS):
            size = ax.frame_of(inner) if inner is not None else None
            if ax.AX.AXUIElementSetAttributeValue(bar, "AXValue", far) != 0:
                return False
            if moved:  # 一跳过去就算滚了（出声、光标跟上），再等有没有加载出新内容
                moved()
                moved = None
            time.sleep(EDGE_SETTLE)
            if inner is None or ax.frame_of(inner) == size:  # 内容没变长：真到头了（往上翻聊天记录也会在上面加载出更早的）
                return True
        return False  # 一直在加载新内容：没到真正的底

    def _swipe_to_edge(self, direction: str, ref: str | None, moved: Callable[[], None] | None) -> bool:
        """连着快划（每下几屏），画面不再变就是到头了。scroll_moved = 到底动没动过。"""
        height = self.view_height(ref)
        self.scroll_moved = False
        for _ in range(EDGE_SWIPES):
            shot = self._shot()
            if self.touch():  # 触屏：甩几下（靠惯性），不一屏一屏慢慢拖
                self.swipe(direction, height * EDGE_SCREENS, ref, fling=True)
            else:
                self.scroll_by(direction, height * EDGE_SCREENS, ref)
            if not self._shown_change(shot):
                return True
            self.scroll_moved = True
            if moved:
                moved()
                moved = None
        return False  # 划了这么多下还在动：内容太长或一直在加载，没到真正的头

    def scroll_at(self, x: float, y: float, dy: int, dx: int = 0) -> None:
        """在 (x, y) 滚滚轮，只发给这个程序：和点、拖一样走按窗口发送（网页内容在后台也收得到）；不行再用公开接口。"""
        if self.touch():  # 触屏：滚轮换成手指划
            for amount, way in ((dy, "up" if dy > 0 else "down"), (dx, "left" if dx > 0 else "right")):
                if amount:
                    self.swipe(way, abs(amount) * LINE_POINTS, fling=True)
            return
        g = self._gesture_at(x, y)
        if g is not None:
            g.focus()
            g.wheel((x, y), dy, dx)
            return
        event = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, dy, dx)
        Quartz.CGEventSetLocation(event, (x, y))
        Quartz.CGEventPostToPid(self._pid, event)
