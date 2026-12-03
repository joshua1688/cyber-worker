"""输入：点、按键、打字、拖、悬停（发给程序，不动你的鼠标键盘）"""

from __future__ import annotations

import subprocess
import threading
import time
from contextlib import suppress

import Quartz
from AppKit import NSApplicationActivateIgnoringOtherApps

from cyber_worker.flow.io.mac import ax, programs
from cyber_worker.flow.io.mac.app_changes import (
    AX_POLL,
    AX_POLLS,
)
from cyber_worker.flow.io.mac.app_read import (
    INPUTS,
    LABEL_CHARS,
)
from cyber_worker.flow.io.mac.ax import (
    AX_BUSY,
    AX_TIMEOUT,
    Spot,
    ax_press,
    inside,
    rect_within,
    secure,
    selection,
    text_of,
    walk,
)
from cyber_worker.flow.io.mac.programs import (
    front_bundle,
)
from cyber_worker.flow.io.mac.system import (
    MODS,
    key_event,
)
from cyber_worker.flow.io.mac_post import HOLD_PRIMER_GAP, Gesture
from cyber_worker.flow.live import LiveError
from cyber_worker.flow.locator.text import normalize

CHAR_KEYS = {".": "点", "+": "加", "-": "减", "*": "乘", "×": "乘", "x": "乘", "X": "乘", "/": "除", "÷": "除"}


# 系统语言不同，按钮叫法不同
NAMES = {**{d: (d,) for d in "0123456789"},
         "点": ("点", "小数点", "Decimal", "decimal", "Point"), "加": ("加", "Add", "add"), "减": ("减", "Subtract", "subtract"),
         "乘": ("乘", "Multiply", "multiply"), "除": ("除", "Divide", "divide"), "等于": ("等于", "Equals", "equals"),
         "全部清除": ("全部清除", "All Clear", "清除", "Clear")}


FRONT = threading.Lock()  # 把程序换到前台做一下：几个帮手不能同时换，不然前台被抢来抢去


HOLD_KEY_MAX = 10.0  # 按住一个键最多多久


CONTENT_POINTS = 200  # 找内容在哪时最多看这么多个控件


BUTTONS = {"left": (Quartz.kCGMouseButtonLeft, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp,
                     Quartz.kCGEventLeftMouseDragged),
            "right": (Quartz.kCGMouseButtonRight, Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp,
                      Quartz.kCGEventRightMouseDragged),
            "middle": (Quartz.kCGMouseButtonCenter, Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp,
                       Quartz.kCGEventOtherMouseDragged)}


FOCUS_UP = 8  # 给要滚的那一块焦点时，最多往外找几层


READ_BACK_WAIT = 0.5  # 写完字最多等多久再对一遍


class InputMixin:
    """MacApp 的一部分（mixin）：输入：点、按键、打字、拖、悬停（发给程序，不动你的鼠标键盘）"""

    def _op(self, kind: str, info: dict | None = None) -> None:
        if getattr(self, "_feed", None) is not None:
            self._watch()  # 第一次动这个程序：挂上它的通知
            self._mark = self._cursor = self._feed.seq  # 从这一下开始算「之后的变化」
            self._before = self._frame() if self._frame is not None else None
        if self.on_op is not None:
            with suppress(Exception):
                self.on_op(kind, info or {})

    def click(self, ref: str) -> None:
        """只有确实没按上才换办法。按下去了但画面没变是「不确定」：可能只是程序慢，再点一次可能发两遍、把勾选又关掉。"""
        element = self._element(ref)
        if isinstance(element, Spot):  # 截图上认出来的：点那个位置（往窗口发真实的点击，不动你的鼠标）
            x, y, w, h = element.rect
            self._click_in_window(x + w / 2, y + h / 2)
            return
        if ax.attr(element, "AXRole") in INPUTS:
            ax.AX.AXUIElementSetAttributeValue(element, "AXFocused", True)
            self._input, self._fresh, self._unsure = element, True, None
            return
        rect = ax.frame_of(element)
        again = self._unsure == element
        self._unsure = None
        if again and rect is not None:  # 模型看过画面，确认上一下没起作用：有的按钮要程序在前台才响应
            x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
            self._while_front(lambda: self._click_in_window(x, y))
            return
        before = self._looks()
        pressed = ax_press(element)
        if self._changed(before):
            return
        # 用 iOS 技术做的程序（比如时钟）说按了却没反应，只有它们才接着试
        if pressed == "busy" or (pressed and not self._ios_app()):
            self._unsure = element
            return
        if rect is None:
            if not pressed:
                raise LiveError("这个东西按不下去")
            return
        x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        self._click_in_window(x, y)  # 往它的窗口发一次真实的点击
        if self._changed(before):
            return
        if self._ios_app():
            self._while_front(lambda: self._click_in_window(x, y))  # 有的按钮要程序在前台才响应：到前台点一下，马上还回去
        else:
            self._unsure = element

    def _ios_app(self) -> bool:
        """这个程序是不是用 iOS 技术做的（链接了 iOSSupport 里的 UIKit）。每个程序查一次。"""
        known = self._now.get("ios")
        if known is None:
            app = self._now.get("app")
            path = str(app.executableURL().path()) if app is not None and app.executableURL() else ""
            got = subprocess.run(["otool", "-L", path], capture_output=True, text=True, timeout=5).stdout if path else ""
            known = self._now["ios"] = "iOSSupport" in got
        return known

    def _post_text(self, text: str) -> None:
        """发一个真的按键（中文也行），只给这个程序。"""
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventKeyboardSetUnicodeString(event, len(text.encode("utf-16-le")) // 2, text)
            Quartz.CGEventPostToPid(self._pid, event)

    def _while_front(self, act) -> None:
        """让程序到前台做一件事，马上把焦点还给用户。这一瞬间你打的字可能进它，所以只在别的办法都不行时用。"""
        app = self._now.get("app")
        if app is None:
            act()
            return
        with FRONT:
            self._front_now(app, act)

    @staticmethod
    def _front_now(app, act) -> None:
        front = front_bundle()
        try:
            app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
            time.sleep(0.15)
            act()
            time.sleep(AX_POLL * AX_POLLS)  # 这里要等够再还焦点：还早了程序可能不再响应
        finally:
            back = programs.NSRunningApplication.runningApplicationsWithBundleIdentifier_(front) if front else []
            if back:
                back[0].activateWithOptions_(NSApplicationActivateIgnoringOtherApps)

    def _click_in_window(self, x: float, y: float, button: str = "left", count: int = 1, mods: tuple[str, ...] = ()) -> bool:
        """只发给这个程序的点击：不动你的鼠标，也不抢你正在用的窗口。count：连点几下（2 = 双击）。
        连点的几下是同一个手势：只抢一次焦点、只垫一下，每一下标明是第几下，程序才认成双击。"""
        g = self._gesture_at(x, y)
        if g is None:
            return False
        code, down, up, _ = BUTTONS[button]
        flags = 0
        for mod in mods:
            flags |= MODS.get(mod.casefold(), 0)
        g.focus()
        g.prime((x, y))
        for n in range(1, max(1, count) + 1):
            for kind in (down, up):
                g.send(kind, (x, y), state=n, button=code, flags=flags)
                time.sleep(0.05)
        return True

    def _gesture_at(self, x: float, y: float) -> Gesture | None:
        """发给 (x, y) 处这个程序的窗口（弹出的小窗口在主窗口前面）；都不在那里就发给主窗口。"""
        listed = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        mine = [w for w in listed if w.get("kCGWindowOwnerPID") == self._pid and w.get("kCGWindowLayer") == 0]
        hit = next((w for w in mine if inside(w["kCGWindowBounds"], x, y)), None)
        if hit is None:
            try:
                hit = self._cg_window()
            except LiveError:
                return None
        b = hit["kCGWindowBounds"]
        return Gesture(self._pid, int(hit["kCGWindowNumber"]), (float(b["X"]), float(b["Y"])))

    def _cg_window(self) -> dict:
        listed = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        mine = [w for w in listed if w.get("kCGWindowOwnerPID") == self._pid and w.get("kCGWindowLayer") == 0]
        if not mine:
            raise LiveError("找不到这个程序的窗口")
        frame = ax.frame_of(self._win) if self._now.get("borrowed") and len(mine) > 1 else None
        if frame is not None:  # 借来的窗口：程序还开着用户自己的别的窗口，按位置大小认出借的是哪一个，不挑最大的
            def off(w: dict) -> float:
                b = w["kCGWindowBounds"]
                return abs(b["X"] - frame[0]) + abs(b["Y"] - frame[1]) + abs(b["Width"] - frame[2]) + abs(b["Height"] - frame[3])
            return min(mine, key=off)
        # 弹出的对话框排在最前面，但它不是主窗口：认错了会以为窗口跑了
        return max(mine, key=lambda w: w["kCGWindowBounds"]["Width"] * w["kCGWindowBounds"]["Height"])

    def press_at(self, x: float, y: float) -> None:
        """回放：按这个位置上的东西（输入框就是点进去）。"""
        err, element = ax.AX.AXUIElementCopyElementAtPosition(ax.AX.AXUIElementCreateApplication(self._pid), x, y, None)
        for _ in range(5):
            if err != 0 or element is None:
                break
            role = ax.attr(element, "AXRole")
            if role in INPUTS:
                ax.AX.AXUIElementSetAttributeValue(element, "AXFocused", True)
                self._input, self._fresh = element, True
                return
            before = self._looks()
            err = ax.AX.AXUIElementPerformAction(element, "AXPress")
            if err == AX_BUSY:  # 可能已经按了，不能再按
                return
            if err == 0:
                if not self._changed(before) and self._ios_app():  # 和模型操作时一样：只有 iOS 技术的程序才接着试
                    self._click_in_window(x, y)
                    if not self._changed(before):
                        self._while_front(lambda: self._click_in_window(x, y))
                return
            element = ax.attr(element, "AXParent")
        if self._click_in_window(x, y):
            return
        raise LiveError("这个位置上没有能按的东西，窗口可能变了")

    def _press_key_button(self, ch: str) -> None:
        """没有输入框的程序（计算器）：打字 = 按上面对应的键。"""
        if ch.isspace():  # 算式里的空格不用按
            return
        key = CHAR_KEYS.get(ch) or ch
        wanted = NAMES.get(key, (key,))
        found = walk(self._win, lambda e: ax.attr(e, "AXRole") == "AXButton"
                      and (ax.attr(e, "AXDescription") in wanted or ax.attr(e, "AXTitle") in wanted))
        if not found:
            raise LiveError(f"这个窗口没有能输入的地方，也没有「{ch}」这个键")
        if ax.AX.AXUIElementPerformAction(found[0], "AXPress") != 0:
            raise LiveError(f"「{ch}」这个键按不下去")

    def read_back(self, text: str) -> str | None:
        """写完对一遍：框里没有这段字就返回框里现在的内容；对得上或读不了返回 None。"""
        if self._input is None:
            return None
        if secure(self._input):  # 密码框看不到字：只对个数（读不到就不对）
            value = ax.attr(self._input, "AXValue")
            return None if not isinstance(value, str) or not value or len(value) == len(text) else "•" * len(value)
        deadline = time.monotonic() + READ_BACK_WAIT
        while True:
            value = ax.attr(self._input, "AXValue")
            if not isinstance(value, str) or normalize(text) in normalize(value):
                return None
            if time.monotonic() > deadline:
                return " ".join(value.split())[:LABEL_CHARS]
            time.sleep(0.05)

    def type_char(self, ch: str) -> None:
        self._unsure = None
        if self._input is not None and ax.attr(self._input, "AXRole") is None:
            self._input = None  # 记着的框已经不在了（网页换了、弹窗关了）：当没点过
        if self._input is None:  # 没点过输入框：窗口里只有一个就用它（网页里只看网页的，浏览器的地址栏不算）
            page = self._page() if self._web() else None
            inputs = walk(page if page is not None else self._win, lambda e: ax.attr(e, "AXRole") in INPUTS)
            if not inputs:
                self._press_key_button(ch)
                return
            if len(inputs) != 1:
                raise LiveError("有几个输入框，先点要输入的那个")
            self._input, self._fresh = inputs[0], True
        if self._ios_app():  # 用 iOS 技术做的程序：直接改框里的字它不知道（搜索不会触发），要发真的按键
            if self._fresh:
                self._fresh = False
                ax.AX.AXUIElementSetAttributeValue(self._input, "AXValue", "")
            self._post_text(ch)
            time.sleep(0.03)
            return
        if secure(self._input):  # 密码框读回来是圆点：接着写的是自己记着的那段，不是读到的
            self._secret = ("" if self._fresh else self._secret) + ch
            self._fresh = False
            err = ax.AX.AXUIElementSetAttributeValue(self._input, "AXValue", self._secret)
            if err != 0:
                raise LiveError("这个输入框写不进去")
            return
        value = ax.attr(self._input, "AXValue")
        kept = "" if self._fresh or not isinstance(value, str) else value  # 点进去后第一个字替换旧内容（字典会留着上次查的词）
        self._fresh = False
        picked = selection(self._input, kept)
        caret = None
        if picked is not None:  # 有选中（比如全选过）：像真键盘一样，新字替换选中的那段
            start, length = picked
            kept, caret = kept[:start] + ch + kept[start + length:], start + len(ch)
        elif self._caret is not None and selection(self._input, kept, empty=True) == (self._caret, 0):
            start = self._caret  # 上一下替换在中间：光标是自己放的，接着在那里插
            kept, caret = kept[:start] + ch + kept[start:], start + len(ch)
        else:
            kept += ch
        self._caret = None
        err = ax.AX.AXUIElementSetAttributeValue(self._input, "AXValue", kept)
        if err != 0:
            raise LiveError("这个输入框写不进去")
        at = None if caret is None else ax.AX.AXValueCreate(
            ax.AX.kAXValueCFRangeType, (len(kept[:caret].encode("utf-16-le")) // 2, 0))
        # 写回后光标会跑到末尾：放回新字后面
        if at is not None and caret < len(kept) and ax.AX.AXUIElementSetAttributeValue(
                self._input, "AXSelectedTextRange", at) == 0:
            self._caret = caret

    def tap(self, key: str) -> None:
        """连按里的一下：模型已经想好了一串，只发键，不等反应，也不算「没按上」。"""
        self._unsure = None
        parsed = key_event(key)
        if parsed is None:
            raise LiveError(f"不认识这个按键：{key}")
        self._same_windows()
        self._post_key(key)
        self._fresh = False
        self._tapped = self._window_count()

    def press_key(self, key: str) -> None:
        self._same_windows()
        again = self._unsure == key.casefold()
        self._unsure = None
        parsed = key_event(key)
        if parsed is None:
            raise LiveError(f"不认识这个按键：{key}")
        code, flags = parsed

        def post() -> None:
            for down in (True, False):  # 只发给这个程序，不进你正在用的窗口
                event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
                Quartz.CGEventSetFlags(event, flags)
                Quartz.CGEventPostToPid(self._pid, event)
                time.sleep(0.02)

        if again:  # 模型看过画面，确认上一下没起作用
            self._while_front(post)
            return
        before = self._looks()
        confirm = self._input is not None and key.casefold() in {"enter", "return", "回车"}
        # 网页里的输入框：「确认」它答应了却什么也不做（搜索不会开始），要发真的回车键
        if confirm and not self._web() and ax.AX.AXUIElementPerformAction(self._input, "AXConfirm") in (0, AX_BUSY):
            if not self._changed(before):  # 程序说确认了不等于真的确认了（有的程序什么也不做就答应）
                self._unsure = key.casefold()
            return
        post()
        self._fresh = False  # 按过键（比如全选）：接着打字由程序自己处理
        if not self._changed(before) and not flags:  # 组合键可能是复制这类看不出变化的，不算数
            if self._ios_app():
                self._while_front(post)
            else:  # 可能只是程序慢：回车再按一次可能发两遍
                self._unsure = key.casefold()

    def _center(self, ref: str | None = None) -> tuple[float, float]:
        rect = self.rect(ref) if ref else None
        rect = rect or ax.frame_of(self._win)
        return (rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)

    def _content_point(self) -> tuple[float, float]:
        """内容在哪：上次读到的画面上那些控件的中间（取中位数，标题栏、输入框这类边上的不会把它拉偏）。没有就窗口中间。"""
        win = ax.frame_of(self._win) if self._win is not None else None
        centers = [(r[0] + r[2] / 2, r[1] + r[3] / 2) for e in list(self._seen.values())[:CONTENT_POINTS]
                   if (r := ax.frame_of(e)) is not None and r[2] > 0 and r[3] > 0 and (win is None or rect_within(r, win))]
        if not centers:
            return self._center()
        xs, ys = sorted(c[0] for c in centers), sorted(c[1] for c in centers)
        return xs[len(xs) // 2], ys[len(ys) // 2]

    def _focus_on(self, ref: str) -> None:
        """翻页键只滚焦点所在的那一块：从要滚的内容往外找，第一个接得住焦点的就是它。不用到前台，也不动鼠标。"""
        element = self._element(ref)
        for _ in range(FOCUS_UP):
            if element is None:
                return
            ax.AX.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT)
            if ax.AX.AXUIElementSetAttributeValue(element, "AXFocused", True) == 0 and ax.attr(element, "AXFocused"):
                return
            element = ax.attr(element, "AXParent")

    def focus_note(self) -> str:
        """键盘焦点在哪：翻页只滚有焦点的那一块，模型要知道。"""
        focused = ax.attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXFocusedUIElement")
        if focused is None:
            return ""
        role = ax.attr(focused, "AXRole")
        name = text_of(focused).strip()
        if role in INPUTS:
            return f"键盘焦点在输入框「{name[:20]}」，要翻内容就在 scroll 的 target 写那块内容里的一段字"
        return f"键盘焦点在「{name[:20]}」" if name else ""

    def hold_key(self, key: str, seconds: float) -> None:
        """按住一个键一会儿再松开（游戏里一直走、长按出菜单）。只发给这个程序。"""
        parsed = key_event(key)
        if parsed is None:
            raise LiveError(f"不认识这个按键：{key}")
        code, flags = parsed
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPostToPid(self._pid, event)
            if down:
                time.sleep(max(0.05, min(seconds, HOLD_KEY_MAX)))

    def _post_key(self, key: str) -> None:
        code, flags = key_event(key)
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPostToPid(self._pid, event)
            time.sleep(0.02)

    def click_at(self, x: float, y: float, button: str = "left", count: int = 1, mods: tuple[str, ...] = ()) -> None:
        self._click_in_window(x, y, button, count, mods)

    def click_with(self, ref: str, button: str = "left", count: int = 1, hold: float = 0.0,
                   modifiers: tuple[str, ...] = ()) -> None:
        """双击、右键、长按、按住修饰键点。"""
        x, y = self._center(ref)
        if hold:
            self.mouse_event("down", x, y, button)
            time.sleep(min(hold, 10.0))
            self.mouse_event("up", x, y, button)
            return
        element = self._element(ref)
        same = (element, button, count, modifiers)
        again = self._unsure == same
        self._unsure = None
        if again:  # 模型看过画面，确认上一下没起作用
            self._while_front(lambda: self.click_at(x, y, button, count, modifiers))
            return
        before = self._looks()
        if button == "right" and not modifiers and ax.AX.AXUIElementPerformAction(element, "AXShowMenu") in (0, AX_BUSY):
            if not self._changed(before):
                self._unsure = same
            return
        self.click_at(x, y, button, count, modifiers)
        if not self._changed(before):
            if self._ios_app():
                self._while_front(lambda: self.click_at(x, y, button, count, modifiers))
            else:
                self._unsure = same

    def mouse_event(self, kind: str, x: float, y: float, button: str = "left") -> None:
        """按下、拖着走、松开（长按和拖动用）。按下时开始一个手势，拖动和松开沿用它（同一个窗口、同一个编号）。"""
        code, down, up, moved = BUTTONS[button]
        g = self._held if kind != "down" else None
        if g is None:
            g = self._gesture_at(x, y)
            if g is None:
                raise LiveError("找不到这个程序的窗口")
            if kind == "down":
                g.focus()
                g.prime((x, y), HOLD_PRIMER_GAP)  # 按住类（拖、长按）：等屏幕外那一下的事件先到，不插进拖动中间
        self._held = None if kind == "up" else g
        g.send({"down": down, "up": up, "drag": moved}[kind], (x, y), button=code)

    def hover(self, ref: str) -> None:
        self.hover_at(*self._center(ref))

    def hover_at(self, x: float, y: float) -> None:
        g = self._gesture_at(x, y)
        if g is None:
            return
        g.focus()
        g.move((x, y))

    def drag(self, ref: str, to: str, steps: int = 12) -> None:
        start, end = self._center(ref), self._center(to)
        self.mouse_event("down", *start)
        for i in range(1, steps + 1):
            self.mouse_event("drag", start[0] + (end[0] - start[0]) * i / steps, start[1] + (end[1] - start[1]) * i / steps)
            time.sleep(0.02)
        self.mouse_event("up", *end)

    def clear_field(self) -> None:
        self._fresh = True
