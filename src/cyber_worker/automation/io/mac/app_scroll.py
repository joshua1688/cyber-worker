"""滚动：按屏滚、滚到某个位置、滚到头、把控件滚进画面"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import Quartz

from cyber_worker.automation.act.gestures import STROKE_MAX
from cyber_worker.automation.io.mac import ax, inner_scroll
from cyber_worker.automation.io.mac.app_touch import PAGE as TOUCH_PAGE
from cyber_worker.automation.io.mac.ax import (
    Spot,
)
from cyber_worker.automation.io.mac.scrolling import (
    REVEAL_START,
    REVEAL_WAIT,
    glide_bar,
    in_view,
    scroller_of,
    span_of,
)
from cyber_worker.automation.live import LiveError, Rect
from cyber_worker.automation.vision.longshot import MIN_NEW, SAME_ROW, Long, gray
from cyber_worker.engine.planner.checks import squeeze

# 像人用触控板刷长帖子：远的一下一下划（每下大半屏，有惯性，停住扫一眼再划），近了最后一下慢慢挪到画面中间
TEXT_LONG = 400  # 字：找一句话时每段字取这么长来比
PART_MIN = 4  # 字：只对上一部分也算的，至少要这么长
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
RUSH_GAP = 0.12  # 甩完等这么久看一眼：还在滑也没关系，只看到没到头
RUSH_STILL = 3   # 应用不报到没到头的：连着这么多下控件都没动才算
RUSH_MOST = 25.0  # 秒：一直没到头（会一直加载的列表）最多甩这么久
RUSH_BLANK = 6   # 连着这么多下都读不到字，才当这个应用读不到控件
RUSH_WORDS = 6   # 露出来的字少于这么多条，看不出是不是同一屏
RUSH_SAME = 0.8  # 两次露出来的字有这么多一样，算同一屏：用力甩一下走好几屏，中间不会这么像
EDGE_STILL = 2  # 连着这么多下画面都没动才算到头：一条条长得一样的列表，刚好错开整条时看着像没动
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


def _labels(shown: tuple) -> frozenset[str]:
    return frozenset(label for label, _ in shown if label)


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

    def show_text(self, words: str) -> bool:
        """网页里写着这句话的那一条露出来（系统的「滚到看得见」）：藏在页面里的小滚动框中的，小框自己会滚。
        不在页面上、有好几处分不清是哪一处，就不动，返回 False。"""
        page = self._page()
        if page is None:
            return False
        texts = [(e, squeeze(ax.text_of(e, TEXT_LONG))) for e in ax.walk(page, lambda e: ax.attr(e, "AXRole") == "AXStaticText")]
        for part in dict.fromkeys([words, *words.split()]):  # 表格一行是好几格：整句没有就一格一格地认
            want = squeeze(part)
            hits = [e for e, text in texts if text == want] or [e for e, text in texts if len(want) >= PART_MIN and want in text]
            if len(hits) != 1:
                continue
            return self.bring_into_view(hits[0]) is not None
        return False

    def bring_into_view(self, element) -> bool | None:
        """让它露出来（藏在小滚动框里的，那个框自己会滚），等它停稳：True 挪动了，False 本来就露着，None 程序不会。"""
        if element is None or isinstance(element, Spot):  # 截图认出来的：没有控件可叫
            return None
        before = ax.frame_of(element)
        if ax.AX.AXUIElementPerformAction(element, "AXScrollToVisible") != 0:
            return None
        began = time.monotonic()
        last = before
        while (spent := time.monotonic() - began) < REVEAL_WAIT:
            time.sleep(0.05)
            now = ax.frame_of(element)
            if now is None or (now == last and (now != before or spent > REVEAL_START)):
                break
            last = now
        if last == before:
            return False
        self._flicked()
        return True

    def page_items(self) -> list[tuple[Any, Rect]]:
        """网页里每一段字和包着它的那块，现在各在哪（画面外的也有）。"""
        page = self._page()
        if page is None:
            return []
        out = []
        for e in ax.walk(page, lambda e: ax.attr(e, "AXRole") == "AXStaticText"):
            for item in (e, ax.attr(e, "AXParent")):
                rect = ax.frame_of(item) if item is not None else None
                if rect is not None:
                    out.append((item, rect))
        return out

    def bottom_of_moved(self, items: list[tuple[Any, Rect]]) -> Callable[[], float | None] | None:
        """滚了一下以后，跟着动的那些里最靠下的一个：回一个函数，随时问它的底边现在在哪（屏幕坐标，点）。没有动的是 None。"""
        moved = [(now[1] + now[3], e) for e, was in items
                 if (now := ax.frame_of(e)) is not None and abs(now[1] - was[1]) >= 1 and abs(now[3] - was[3]) < 1]
        if not moved:
            return None
        last = max(moved, key=lambda m: m[0])[1]

        def bottom() -> float | None:
            rect = ax.frame_of(last)
            return rect[1] + rect[3] if rect is not None else None
        return bottom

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
            self.scroll_at(*self.scroll_point(ref), dy, dx)

        again = self._unsure == f"滚动 {direction}"
        self._unsure = None
        self.scroll_moved = None
        if self.touch():  # 触屏：手指划，不发滚轮、翻页键
            shot = self._shot()
            area, _ = self.swipe_area(direction, self._center(ref) if ref else None)
            span = area[3] if dy else area[2]
            # 读得到控件的列表按住拖过去：甩出去靠惯性，走多远没准，超过一屏中间几条就漏了。一屏一页的、读不到控件的照样甩
            drag = self.pulse() is not None and self.page_shown(direction) is None
            far = span * (min(TOUCH_PAGE, STROKE_MAX) if drag else TOUCH_PAGE) * min(1.0, amount / 5)
            self.swipe(direction, far, ref, fling=not drag)
            self.scroll_moved = self._shown_change(shot, area)
            if self.scroll_moved is False:  # 没反应：有的页面不认甩、只认拖，有的反过来，换一种再试
                self.swipe(direction, far, ref, fling=drag)
                self.scroll_moved = self._shown_change(shot, area)
            return
        if dy and not dx and self.from_picture():  # 截图认出来的画面（微信）：翻页键、几格滚轮常常不动，按看得见的高度划一下
            shot = self._shot()
            self.scroll_by(direction, self.view_height(ref) * PAGE_SHARE * min(1.0, amount / 5), ref)
            self.scroll_moved = self._shown_change(shot)
            return
        if ref and self.page_frame() is not None and self.bring_into_view(self._seen.get(ref)):
            self.scroll_moved = True  # 指明的那一项本来藏着：露出来就是要滚到的地方，再滚就过了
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
        if ref and self.page_frame() is not None:  # 网页里指明了滚哪块：滚轮对着它；翻页键翻的是整页
            wheel()
            if self._changed(before, self._view):
                return
        if key:
            self._post_key(key)
            if self._changed(before, self._view):
                return
        wheel()
        if not self._changed(before, self._view) and not self._scroll_box(None, dy, dx):  # 也可能已经到头了
            self._unsure = f"滚动 {direction}"

    def _scroll_box(self, ref: str | None, dy: int, dx: int = 0) -> bool:
        """滚网页里自己带滚动的小框（条款、清单）：指了行就是那行所在的，没指就是唯一的那个。滚动了没有。"""
        page = self._page() if self._web() else None
        spot = inner_scroll.point(page, self._seen.get(ref) if ref else None) if page is not None else None
        if spot is None:
            return False
        before = self._view()
        self.scroll_at(*spot, dy, dx)
        return self._changed(before, self._view)

    def view_rect(self, ref: str | None = None) -> Rect | None:
        """要滚的那块在屏上的范围（点）：有滚动区域按它，没有按窗口。滚到某一条时按它的顶对齐。"""
        if self.touch():
            return self.swipe_area("down", self._center(ref) if ref else None)[0]
        bar = self._bar("down", ref)
        area = ax.frame_of(ax.attr(bar, "AXParent")) if bar is not None else None
        if area is None:
            area = ax.frame_of(self._win) if self._win is not None else None
        return area

    def view_height(self, ref: str | None = None) -> float:
        """要滚的那块看得见多高（点）：有滚动区域按它，没有按窗口。"""
        area = self.view_rect(ref)
        return float(area[3]) if area else 0.0

    def fling_by(self, direction: str, points: float, ref: str | None = None) -> None:
        """大约滚这么远就行（跳着找一段）：触屏上快甩，靠惯性走；别的和 scroll_by 一样。"""
        if direction in ("up", "down") and self.touch():
            self._op("scroll", {"dy": FLICK_TICKS if direction == "down" else -FLICK_TICKS})
            self.swipe(direction, points, ref, fling=True)
            return
        self.scroll_by(direction, points, ref)

    def scroll_by(self, direction: str, points: float, ref: str | None = None) -> None:
        """按距离滚（点）：一下划过去，先快后慢。读长内容时按看得见的高度定滚多远，不是固定几格。
        先在后台按像素滚；画面没动就到前台再滚（有的程序后台不理滚轮，比如微信），能滚的办法按程序记住。"""
        sign = {"up": 1, "down": -1}.get(direction, 0)
        total = round(points)
        if not sign or total <= 0:
            return
        self._op("scroll", {"dy": FLICK_TICKS if sign < 0 else -FLICK_TICKS})
        if self.touch():
            self._streak = True
            try:
                self.swipe(direction, total, ref)
            finally:
                self._streak = False
            return
        at = self.scroll_point(ref)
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

    def _shown_change(self, before, area: Rect | None = None) -> bool:
        """滚完画面变没变（按截图比：读不到控件的程序也看得出）。没有之前的截图就当变了，不白试别的办法。
        area：只比屏幕上的这一块（评论区上面还在播视频时，整个画面比不出来）。"""
        if before is None:
            return True
        time.sleep(SHOW_WAIT)
        after = self._shot()
        if after is None or after.shape != before.shape:
            return True
        if area is not None:
            (x0, y0, w, h), (x, y, aw, ah) = self._bounds(), area
            kx, ky = before.shape[1] / w, before.shape[0] / h
            rows = slice(max(0, round((y - y0) * ky)), round((y + ah - y0) * ky))
            cut = rows, slice(max(0, round((x - x0) * kx)), round((x + aw - x0) * kx))
            if before[cut].size:
                before, after = before[cut], after[cut]
        return scrolled_between(before, after)

    def scroll_to(self, direction: str, where: float, ref: str | None = None) -> bool:
        """滚到整段内容的某个位置（0 开头、1 结尾，像拖滚动条）：模型按顺序估出要的在哪，一下过去。
        direction 只用来分竖着还是横着。设不了滚动条返回 False。"""
        bar = self._bar(direction, ref)
        if bar is None:
            if direction in ("up", "down") and (where <= 0 or where >= 1):  # 两头不用滚动条也到得了
                self.scroll_edge("down" if where >= 1 else "up", ref)
                return True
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
        if scroller is None and not horizontal and (bar := self.console_bar()) is not None:
            return bar
        return ax.attr(scroller, "AXHorizontalScrollBar" if horizontal else "AXVerticalScrollBar") if scroller else None

    def scroll_edge(self, direction: str, ref: str | None = None, moved: Callable[[], None] | None = None) -> bool:
        """一下滚到这个方向的尽头（像 End / Home 键）：最新的在最下面时不用一屏一屏翻。
        滚到底又加载出新内容的（网页常见），接着到底，直到不再变长。返回是不是真到头了。"""
        self.scroll_moved = None
        # 截图认出来的画面（微信）、触屏：没有滚动条、不理 Home / End，
        if direction in ("up", "down") and (self.from_picture() or self.touch()):
            return self._swipe_to_edge(direction, ref, moved)     # 一下下快划，划到画面不再变才算到头
        whole = {"up": inner_scroll.WHEEL_FAR, "down": -inner_scroll.WHEEL_FAR}.get(direction, 0)
        if ref and whole and self._scroll_box(ref, whole):
            return True
        far = 1.0 if direction in ("down", "right") else 0.0
        bar = self._bar(direction, ref)
        if bar is None:  # 没有能直接设的滚动条：按 End / Home
            key = EDGE_KEYS.get(direction)
            if key is None:
                self.scroll(direction, 50, ref)
                return False
            if whole and self._scroll_box(None, whole):  # 整页不用滚，能滚的只有里面那个小框
                return True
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
        """连着快划（每下几屏），连着 EDGE_STILL 下画面都不变就是到头了。scroll_moved = 到底动没动过。"""
        if self.touch() and (first := self.pulse()) is not None:
            return self._rush_to_edge(direction, ref, moved, first)
        area = self.view_rect(ref) if self.touch() else None
        height = area[3] if area else self.view_height(ref)
        self.scroll_moved = False
        still = 0
        for _ in range(EDGE_SWIPES):
            shot = self._shot()
            if self.touch():  # 触屏：甩几下（靠惯性），不一屏一屏慢慢拖
                self.swipe(direction, height * EDGE_SCREENS, ref, fling=True)
            else:
                self.scroll_by(direction, height * EDGE_SCREENS, ref)
            if not self._shown_change(shot, area):
                if not self.scroll_moved and ref and not self.touch() and self._beside_main(ref):
                    ref = None  # 对着边上那一栏（会话列表里的名字）一下都没动：要滚的多半是主内容，换到最宽那一栏再试
                    continue
                still += 1
                if still >= EDGE_STILL:
                    return True
                continue
            still = 0
            self.scroll_moved = True
            if moved:
                moved()
                moved = None
        return False  # 划了这么多下还在动：内容太长或一直在加载，没到真正的头

    def _rush_to_edge(self, direction: str, ref: str | None, moved: Callable[[], None] | None, last: tuple) -> bool:
        """触屏上读得到控件的：一下接一下用力甩，甩一下看一眼，到头了马上停手——在顶上再往下拉，很多应用会刷新，内容就换了。"""
        self.scroll_moved = False
        still, blank, end = 0, 0, time.monotonic() + RUSH_MOST
        passed = [_labels(last)]
        while time.monotonic() < end:
            if self.at_edge(direction):
                if direction == "up":
                    return True
                time.sleep(EDGE_SETTLE)  # 到底了常会接着加载
                if self.at_edge(direction):
                    return True
            self.swipe(direction, 1, ref, rush=True)
            time.sleep(RUSH_GAP)
            if (now := self.pulse()) is None:  # 甩得快，这一下还没画出字来：等一等再看，一直没有才算读不到
                blank += 1
                if blank >= RUSH_BLANK:
                    return False
                time.sleep(RUSH_GAP)
                continue
            blank = 0
            words = _labels(now)
            # 顶上再往下拉，「下拉刷新」一直在动，控件的位置每次都不同：露出来的字还是前面那些，就是到头了
            back = len(words) >= RUSH_WORDS and any(len(words & w) >= RUSH_SAME * max(len(words), len(w)) for w in passed)
            passed.append(words)
            if now == last or back:
                still, last = still + 1, now
                if still >= RUSH_STILL:
                    return True
                time.sleep(RUSH_GAP)
                continue
            still, last = 0, now
            self.scroll_moved = True
            if moved:
                moved()
                moved = None
        return False

    def _beside_main(self, ref: str) -> bool:
        """ref 不在最宽的那一栏里。分不出几栏算不是。"""
        pane = self._main_pane()
        return pane is not None and not pane[0] <= self.scroll_point(ref)[0] < pane[1]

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
