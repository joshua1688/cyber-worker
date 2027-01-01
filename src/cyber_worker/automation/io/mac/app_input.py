"""输入：点、按键、打字、拖、悬停（发给程序，不动你的鼠标键盘）"""

from __future__ import annotations

import random
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from itertools import pairwise

import Quartz
from AppKit import NSApplicationActivateIgnoringOtherApps

from cyber_worker.automation.act import human
from cyber_worker.automation.io.mac import ax, click_ways, console, inner_scroll, programs, split_boxes, value_fields
from cyber_worker.automation.io.mac.app_changes import (
    AX_POLL,
    AX_POLLS,
)
from cyber_worker.automation.io.mac.app_read import (
    INPUTS,
    LABEL_CHARS,
)
from cyber_worker.automation.io.mac.ax import (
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
from cyber_worker.automation.io.mac.programs import (
    front_bundle,
)
from cyber_worker.automation.io.mac.system import (
    MODS,
    key_event,
)
from cyber_worker.automation.io.mac.web import OWN_BROWSER
from cyber_worker.automation.io.mac_post import HOLD_PRIMER_GAP, PHASE_MOVE, Gesture
from cyber_worker.automation.live import LiveError
from cyber_worker.automation.locator.text import normalize
from cyber_worker.automation.vision.panes import separators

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


FLIP_WAIT = 0.6  # 按完等多久，勾选、展开的状态还没变就当没按上
READ_BACK_WAIT = 0.5  # 写完字最多等多久再对一遍
CLIPS = ("AXScrollArea", "AXSplitGroup")  # 会把里面的东西裁掉一部分的容器
CLIP_UP = 12  # 往外找这么多层容器
SAME_PLACE = 1.0  # 点：控件的框差不超过这么多就算没挪，落点不重挑
HIT_UP = 6  # 命中测试点到的是控件里面的东西（字、图标）：往外找这么多层看是不是它
AFTER_KEY = (0.02, 0.05)
SELECT_ALL = {"cmd+a", "command+a", "ctrl+a", "control+a", "⌘a", "⌘+a"}
ERASE = {"backspace", "delete", "del", "退格", "删除"}  # 发完一个真按键等程序收下再发下一个（秒，随机：不留固定间隔）
_RNG = random.Random()
WAKE_GAP = 0.25  # 画面外按一下之后，等网页知道窗口活动了


class InputMixin:
    hand: human.HandProfile = human.DEFAULT  # 这个助手的手感（落点散多开）：LiveRunner 按人格给
    """MacApp 的一部分（mixin）：输入：点、按键、打字、拖、悬停（发给程序，不动你的鼠标键盘）"""

    def _op(self, kind: str, info: dict | None = None) -> None:
        if getattr(self, "_feed", None) is not None:
            self._watch()  # 第一次动这个程序：挂上它的通知
            self._mark = self._cursor = self._feed.seq  # 从这一下开始算「之后的变化」
            self._before = self._frame() if self._frame is not None else None
        if self.on_op is not None:
            with suppress(Exception):
                self.on_op(kind, info or {})

    feed_facts: tuple[dict, ...] | list[dict] = ()  # 这次读长内容认出的各条（automation/feed）
    wheel_at: tuple[float, float] | None = None  # 截长图时指定滚轮对着哪（屏幕坐标，点）
    _reading = False  # 读长内容时：点完只比看得见的；当前画面不限条数、长文不截短

    @contextmanager
    def reading(self) -> Iterator[None]:
        """读长内容的这段时间：点「展开」后只比看得见的部分变没变（整页控件树几千个，按一下重读好几遍太慢）；
        当前画面每一条都给、长评论不截短（平时给模型看的有条数和字数上限，读内容时会丢）。"""
        was, self._reading = self._reading, True
        if not was:
            self.feed_facts = []
        try:
            yield
        finally:
            self._reading = was

    def click(self, ref: str, part: str = "") -> None:
        """只有确实没按上才换办法。按下去了但画面没变是「不确定」：可能只是程序慢，再点一次可能发两遍、把勾选又关掉。
        part：这一行里真正能点的那几个字（「点击查看」）：真点时落在它上面。
        系统按钮按了没用、真点才有用的那类控件，这个程序里记住（click_ways），下次直接真点。"""
        self._news = ()
        element = self._element(ref)
        if isinstance(element, Spot):  # 截图上认出来的：点那个位置（往窗口发真实的点击，不动你的鼠标）
            self._click_in_window(*self._aim(element.tap, element))
            return
        if ax.attr(element, "AXRole") in value_fields.ROLES:  # 日期、滑块：打字时程序直接设好，不点开它的日历
            self._input, self._fresh, self._unsure, self._draft = element, True, None, ""
            return
        if ax.attr(element, "AXRole") in INPUTS:
            # 日期、城市这类框要真点一下才弹出来选；光标已经在里面还点它，也是想让它弹
            opens = self._web() and (element == self._input or console.fixed(element))
            ax.AX.AXUIElementSetAttributeValue(element, "AXFocused", True)
            self._input, self._fresh, self._unsure = element, True, None
            if opens and (rect := ax.frame_of(element)) is not None:
                self._click_in_window(*self._aim(rect, element))
            return
        rect = ax.frame_of(element)
        again = self._unsure == element
        self._unsure = None
        if again and rect is not None:  # 模型看过画面，确认上一下没起作用：有的按钮要程序在前台才响应
            x, y = self._aim(rect, element)
            self._while_front(lambda: self._click_in_window(x, y))
            return
        look = self._view if self._reading else self._looks
        before = look()
        target = (click_ways.part_rect(element, part) if part else None) or rect
        program = self._bundle()
        dead = target is not None and click_ways.press_is_dead(program, element)
        web = self._web()
        writing = web and self.web_editor()  # 正在写富文本：系统的「按」会把焦点抢到按钮上，光标一丢，加粗、列表都落空
        dead = dead or (web and target is not None and (writing or not ax.can_press(element)))
        if web and dead and target is not None and inner_scroll.covered(element, target) and self.bring_into_view(element):
            target = (click_ways.part_rect(element, part) if part else None) or ax.frame_of(element) or target
            before = look()
        state = ax.state_of(element) if web else None
        pressed = None if dead else ax_press(element)
        if not dead and self._changed(before, look):
            return
        if pressed == "pressed" and state is not None and target is not None and not self._flipped(element, state):
            # 有的网页自己画的勾选框、折叠不理系统的「按」，照样回报按了：看得出状态没变，就真点一下
            self._click_in_window(*self._aim(target, element))
            self._changed(before, look)
            return
        # 用 iOS 技术做的程序（比如时钟）说按了却没反应，只有它们才接着试；说好要点哪几个字的也接着真点
        if not dead and (pressed == "busy" or (pressed and not part and not self._ios_app())):
            self._unsure = element
            return
        if target is None:
            if not pressed:
                raise LiveError("这个东西按不下去")
            return
        for k in range(2 if part else 1):  # 点空了（落在这行不能点的那截上）：在那几个字上换一个点再试一次
            x, y = self._aim(target, element) if k == 0 else (target[0] + target[2] / 2, target[1] + target[3] / 2)
            self._click_in_window(x, y)  # 往它的窗口发一次真实的点击
            if self._changed(before, look):
                if not dead and pressed:
                    click_ways.learn_real_click(program, element)
                return
        if self._ios_app():
            self._while_front(lambda: self._click_in_window(x, y))  # 有的按钮要程序在前台才响应：到前台点一下，马上还回去
        else:
            self._unsure = element

    @staticmethod
    def _flipped(element, before) -> bool:
        """这个控件的状态（展开、勾选）变了没有：隔一会儿看一次，最多等 FLIP_WAIT。"""
        deadline = time.monotonic() + FLIP_WAIT
        while ax.state_of(element) == before:
            if time.monotonic() > deadline:
                return False
            time.sleep(0.05)
        return True  # 整个控件不在了也算：按下去页面就换了

    def click_part(self, ref: str, part: str) -> None:
        """点一行里真正能点的那几个字（「展开回复」那一行只有「点击查看」是链接）。"""
        self.click(ref, part)

    def tap_rect(self, ref: str) -> tuple[float, float, float, float] | None:
        """点它时点哪一块：整个控件；正中间被别的东西盖住的是露出来的那一截。"""
        element = self._element(ref)
        return element.tap if isinstance(element, Spot) else ax.frame_of(element)

    # 这一下的落点：（控件, 点的那块, 点）。做完就清掉（mac_live._operation）
    _landing: tuple[object, tuple, tuple[float, float]] | None = None

    def landing(self, ref: str, part: str = "") -> tuple[float, float]:
        """点它（或它里面的 part 那几个字）会落在哪一点：光标先去这里，真按下去也是这一点。"""
        rect = self.part_rect(ref, part) if part else self.tap_rect(ref)
        return self._aim(rect, self._element(ref)) if rect else self._center(ref)

    def part_rect(self, ref: str, part: str):
        """那几个字在屏幕上的框；量不出就是整个控件的框。"""
        element = self._element(ref)
        if isinstance(element, Spot):
            return element.rect
        return click_ways.part_rect(element, part) or ax.frame_of(element)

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
        """发一个真的按键（中文也行），只给这个程序。按住一会儿再松，像人按键（不是瞬间按下松开）。"""
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventKeyboardSetUnicodeString(event, len(text.encode("utf-16-le")) // 2, text)
            Quartz.CGEventPostToPid(self._pid, event)
            if down:
                time.sleep(human.key_dwell(_RNG))

    def _aim(self, rect, element=None) -> tuple[float, float]:
        """在控件的有效可点区域里挑一个像人的落点（中心附近，不总是正中间）。
        element：系统认得的控件：先裁掉滚出去、被窗口边挡住的那部分，挑的点还要命中测试确认点下去就是它
        （不是盖在上面的别的东西）。截图上认出来的只有一个框，就在框里挑。
        一次操作只挑一回：控件没挪就一直用同一点，光标停的地方和按下的地方才是同一处。"""
        kept = self._landing
        same = kept is not None and (kept[0] == element or (isinstance(kept[0], Spot) and isinstance(element, Spot)))
        if kept is not None and same and max(abs(a - b) for a, b in zip(kept[1], rect)) <= SAME_PLACE:
            return kept[2]
        point = self._pick_point(rect, element)
        self._landing = (element, tuple(rect), point)
        return point

    def _pick_point(self, rect, element) -> tuple[float, float]:
        if element is None or isinstance(element, Spot):
            return human.aim(tuple(rect), _RNG, self.hand)
        shown = self._shown_part(element, tuple(rect))
        if shown is None:
            return rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        return human.aim(shown, _RNG, self.hand, hits=lambda x, y: self._lands_on(element, x, y))

    def _shown_part(self, element, rect):
        """控件看得见的那部分：和窗口、外面套着的滚动区域取交集。全看不见就 None。"""
        shown = rect
        win = ax.frame_of(self._win) if self._win is not None else None
        if win is not None:
            shown = ax.intersect(shown, win)
        node = element
        for _ in range(CLIP_UP):
            node = ax.attr(node, "AXParent") if node is not None else None
            if node is None or shown is None:
                break
            if ax.attr(node, "AXRole") in CLIPS and (box := ax.frame_of(node)) is not None:
                shown = ax.intersect(shown, box)
        return shown if shown is not None and shown[2] > 0 and shown[3] > 0 else None

    def _lands_on(self, element, x: float, y: float) -> bool:
        """命中测试：点 (x, y) 落下去，系统认为是这个控件（或它里面的东西，比如选项里的字）。"""
        node = ax.element_at(self._pid, x, y)
        for _ in range(HIT_UP):
            if node is None:
                return False
            if node == element:
                return True
            node = ax.attr(node, "AXParent")
        return False

    def _while_front(self, act) -> None:
        """让程序到前台做一件事，马上把焦点还给用户。这一瞬间你打的字可能进它，所以只在别的办法都不行时用。"""
        app = self._now.get("app")
        if app is None or self.touch():  # 触屏的触摸直接发给设备，不用到前台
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
        if self.touch():
            self.touch_tap(x, y, count)
            return True
        g = self._gesture_at(x, y)
        if g is None:
            return False
        code, down, up, _ = BUTTONS[button]
        flags = 0
        for mod in mods:
            flags |= MODS.get(mod.casefold(), 0)
        if getattr(self, "_now", {}).get("popover"):  # 弹出的卡片本来就有焦点，再给一次它就收起来：只移过去再按
            g.send(Quartz.kCGEventMouseMoved, (x, y), phase=PHASE_MOVE)
        else:
            g.focus()
        if self._needs_primer():
            g.prime((x, y))
        time.sleep(human.settle(_RNG))  # 到了先停一下再按
        for n in range(1, max(1, count) + 1):
            if n > 1:
                time.sleep(human.double_gap(_RNG))
            g.send(down, (x, y), state=n, button=code, flags=flags)
            time.sleep(human.press_dwell(_RNG))
            g.send(up, (x, y), state=n, button=code, flags=flags)
        time.sleep(0.03)
        return True

    def _needs_primer(self) -> bool:
        """画面外垫的那一下，网页常在真的点击之后才收到：刚点开的菜单会被它收起，正在写的框会丢了光标。
        自己的浏览器本来就接受后台的第一下点击，不用垫。"""
        now = getattr(self, "_now", {})
        return now.get("bundle") != OWN_BROWSER and not now.get("popover")  # 弹出的卡片：点在外面它就收起来了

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

    def _shown(self, element) -> bool:
        """还在窗口里看得见（有大小、落在窗口里）。量不了就当看得见。"""
        box, win = ax.frame_of(element), self.frame()
        if box is None or win is None:
            return True
        x, y, w, h = box
        return w > 0 and h > 0 and x < win[0] + win[2] and x + w > win[0] and y < win[1] + win[3] and y + h > win[1]

    def _usable(self, element) -> bool:
        """点过的框还能接着写：看得见，或者只是太高、滚出去了但焦点还在它上面。"""
        if self._shown(element):
            return True
        box = ax.frame_of(element)
        return bool(box and box[2] > 0 and box[3] > 0 and ax.attr(element, "AXFocused"))

    def read_back(self, text: str) -> str | None:
        """写完对一遍：框里没有这段字就返回框里现在的内容；对得上或读不了返回 None。"""
        if self.console() is not None:  # 会折行、可能不回显：看命令的结果
            return None
        if self.touch():
            return self.device_read_back(text)
        if self._input is None:
            return None
        if (role := ax.attr(self._input, "AXRole")) in value_fields.ROLES:
            text, self._draft = self._draft or text, ""
            wrong = value_fields.fill(self._input, role, text)
            self._sliders.pop(self._input, None)
            return wrong
        if secure(self._input):  # 密码框看不到字：只对个数（读不到就不对）
            value = ax.attr(self._input, "AXValue")
            return None if not isinstance(value, str) or not value or len(value) == len(text) else "•" * len(value)
        deadline = time.monotonic() + READ_BACK_WAIT
        while True:
            value = ax.attr(self._input, "AXValue")
            if not isinstance(value, str) or normalize(text) in normalize(value):
                return None
            if len(value) == 1 and text.startswith(value) and split_boxes.spread(self._input, text):  # 一格只收一个字
                return None
            if time.monotonic() > deadline:
                return " ".join(value.split())[:LABEL_CHARS]
            time.sleep(0.05)

    def type_char(self, ch: str) -> None:
        self._unsure, self._all = None, False
        if (box := self.console()) is not None:
            self.console_type(box, ch)
            return
        if self._input is not None and ax.attr(self._input, "AXRole") in value_fields.ROLES:
            self._draft += ch  # 写全了一次设好（read_back）
            return
        if self._input is not None and (ax.attr(self._input, "AXRole") is None or not self._usable(self._input)):
            self._input = None  # 记着的框已经不在了 / 看不见了（网页换了一题、弹窗关了）：当没点过
        if self._input is None:  # 没点过输入框：窗口里只有一个就用它（网页里只看网页的，浏览器的地址栏不算）
            page = self._page() if self._web() else None
            inputs = walk(page if page is not None else self._win, lambda e: ax.attr(e, "AXRole") in INPUTS)
            if not inputs:
                if self.from_picture() or self.touch():  # 设备、读不到控件的程序（微信）：点过的框就是焦点，发真的按键
                    self._post_text(ch)
                    time.sleep(_RNG.uniform(*AFTER_KEY))
                    return
                self._press_key_button(ch)
                return
            focused = ax.attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXFocusedUIElement")
            here = [e for e in inputs if e == focused]  # 双击表格弹出来的编辑格、自动对好的框：光标已经在里面
            if len(inputs) != 1 and not here:
                raise LiveError("有几个输入框，先点要输入的那个")
            self._input, self._fresh = (here or inputs)[0], True
        if self.web_editor() and self._now.get("bundle") == OWN_BROWSER:  # 富文本框会自己改排版：写回整框会越写越乱
            self._type_key(ch)
            return
        if self._ios_app():  # 用 iOS 技术做的程序：直接改框里的字它不知道（搜索不会触发），要发真的按键
            if self._fresh:
                self._fresh = False
                ax.AX.AXUIElementSetAttributeValue(self._input, "AXValue", "")
            self._post_text(ch)
            time.sleep(_RNG.uniform(*AFTER_KEY))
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

    def _field_key(self, key: str) -> bool:
        """点过的输入框里的全选、删除：直接改框里的字。框里的字是直接写进去的，发给后台程序的全选键常常不起作用，
        按过键后接着打的字就接在旧字后面（验证码填错一次就再也改不掉）。做了返回 True。"""
        k = key.casefold().replace(" ", "")
        if self._input is None or self.console() is not None \
                or self._ios_app() or secure(self._input) or ax.attr(self._input, "AXRole") is None:
            return False
        if k in SELECT_ALL:
            value = ax.attr(self._input, "AXValue")
            text = value if isinstance(value, str) else ""
            whole = ax.AX.AXValueCreate(ax.AX.kAXValueCFRangeType, (0, len(text.encode("utf-16-le")) // 2))
            ax.AX.AXUIElementSetAttributeValue(self._input, "AXSelectedTextRange", whole)
            self._fresh, self._all = True, True  # 选中了全部：下一个字替换整框，像真键盘一样
            return True
        if k in ERASE and self._all:  # 全选后按删除：清空
            self._all = False
            if self.web_editor():
                return self._empty(self._input)
            return ax.AX.AXUIElementSetAttributeValue(self._input, "AXValue", "") == 0
        return False

    def tap(self, key: str) -> None:
        """连按里的一下：模型已经想好了一串，只发键，不等反应，也不算「没按上」。"""
        self._unsure = None
        if self._field_key(key):
            return
        self._all = False
        parsed = key_event(key)
        if parsed is None:
            raise LiveError(f"不认识这个按键：{key}")
        self._same_windows()
        if (box := self.console()) is not None:
            self.console_key(box, *parsed)
            return
        self._post_key(key)
        self._fresh = False
        self._tapped = self._window_count()

    def press_key(self, key: str) -> None:
        self._same_windows()
        again = self._unsure == key.casefold()
        self._unsure = None
        if (box := self.console()) is not None:
            if (event := key_event(key)) is None:
                raise LiveError(f"不认识这个按键：{key}")
            self.console_key(box, *event)
            return
        if self._field_key(key):
            return
        self._all = False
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

    def scroll_point(self, ref: str | None = None) -> tuple[float, float]:
        """滚轮落在哪（屏幕坐标）：给了编号对着它，没给对着内容。一定在能滚的那块里面：出了这块，滚的就是外面的了。"""
        if self.wheel_at is not None:
            return self.wheel_at
        return self._inside_region(ref) if ref else self._content_point()

    def _inside_region(self, ref: str) -> tuple[float, float]:
        """这一项露在外面的那部分的中间。网页里它可能藏在一个小滚动框里：位置是照排版算的，落在框外面，先让它露出来。"""
        element, page = self._seen.get(ref), self.page_frame()
        if element is None or page is None or isinstance(element, Spot) or self.touch():
            return self._center(ref)
        self.bring_into_view(element)  # 已经看得见就不动
        rect = ax.frame_of(element)
        shown = ax.intersect(rect, page) if rect is not None else None
        return (shown[0] + shown[2] / 2, shown[1] + shown[3] / 2) if shown is not None else self._center(ref)

    def _content_point(self) -> tuple[float, float]:
        """内容在哪：上次读到的画面上那些控件的中间（取中位数，标题栏、输入框这类边上的不会把它拉偏）。没有就窗口中间。
        是网页就只看网页那一块：滚过以后读到过的内容都出了画面，剩下的全是标签栏、地址栏，对着它们滚不动。"""
        if self.wheel_at is not None:
            return self.wheel_at
        win = ax.frame_of(self._win) if self._win is not None else None
        page = self.page_frame() if win is not None else None
        area = page or win
        centers = [(r[0] + r[2] / 2, r[1] + r[3] / 2) for e in list(self._seen.values())[:CONTENT_POINTS]
                   if (r := ax.frame_of(e)) is not None and r[2] > 0 and r[3] > 0 and (area is None or rect_within(r, area))]
        pane = self._main_pane() if any(isinstance(e, Spot) for e in self._seen.values()) else None
        if pane is not None:  # 截图认出来的画面（读不到控件）：东西散在几栏里，中位数可能落进侧边栏或顶栏，对着最宽那一栏的正中
            return (pane[0] + pane[1]) / 2, (win[1] + win[3] / 2 if win else self._center()[1])
        if not centers:
            return (page[0] + page[2] / 2, page[1] + page[3] / 2) if page is not None else self._center()
        xs, ys = sorted(c[0] for c in centers), sorted(c[1] for c in centers)
        return xs[len(xs) // 2], ys[len(ys) // 2]

    def _main_pane(self) -> tuple[float, float] | None:
        """窗口里最宽的那一栏（左右边的屏幕坐标，点）：主内容一般最宽。分不出几栏是 None。"""
        return max(self._panes(), key=lambda ab: ab[1] - ab[0], default=None)

    def scroll_pane(self, ref: str | None = None) -> tuple[float, float] | None:
        """滚轮落在的那一栏，左右边界占窗口宽的几分之几：截长图只读这一栏。只有一栏是 None。"""
        if self.page_frame() is not None:  # 网页：表格的竖线和分栏线长得一样；哪块在滚由前后两屏比出来
            return None
        panes = self._panes()
        if not panes:
            return None
        x, (x0, _y0, w, _h) = self.scroll_point(ref)[0], self._bounds()
        return next((((a - x0) / w, (b - x0) / w) for a, b in panes if a <= x < b), None)

    def _panes(self) -> list[tuple[float, float]]:
        """按截图上的分栏线分出来的几栏（左右边的屏幕坐标，点）。分不出几栏是空的。"""
        try:
            shot, (x0, _y0, w, _h) = self.capture(), self._bounds()
        except LiveError:
            return []
        k = shot.shape[1] / w if w else 0
        if not k:
            return []
        edges = [0, *separators(shot, k), shot.shape[1]]
        return [(x0 + a / k, x0 + b / k) for a, b in pairwise(edges)] if len(edges) > 2 else []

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
        x, y = self.landing(ref)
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
        if self.touch():
            self.touch_finger(kind, x, y)
            return
        code, down, up, moved = BUTTONS[button]
        g = self._held if kind != "down" else None
        if g is None:
            g = self._gesture_at(x, y)
            if g is None:
                raise LiveError("找不到这个程序的窗口")
            if kind == "down":
                g.focus()
                if self._needs_primer():
                    g.prime((x, y), HOLD_PRIMER_GAP)  # 按住类（拖、长按）：等屏幕外那一下的事件先到，不插进拖动中间
        self._held = None if kind == "up" else g
        g.send({"down": down, "up": up, "drag": moved}[kind], (x, y), button=code)

    def hover(self, ref: str) -> None:
        self.hover_at(*self.landing(ref))

    def hover_at(self, x: float, y: float) -> None:
        g = self._gesture_at(x, y)
        if g is None:
            return
        g.focus()
        if not self._needs_primer() and not self._window_awake():  # 打开后还没点过：网页不理移动，先在画面外按一下
            g.prime((x, y))
            time.sleep(WAKE_GAP)
        g.move((x, y))

    def _window_awake(self) -> bool:
        """这个程序自己的窗口是不是活动的：没点过的后台窗口，程序里没有键盘焦点。"""
        return ax.attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXFocusedUIElement") is not None

    def drag(self, ref: str, to: str, steps: int = 12) -> None:
        start, end = self.landing(ref), self.landing(to)
        if self.touch():  # 触屏：像手指那样拖（先快后慢、略带弧度），不是直线匀速
            self.stroke(start, end)
            return
        self.mouse_event("down", *start)
        for i in range(1, steps + 1):
            self.mouse_event("drag", start[0] + (end[0] - start[0]) * i / steps, start[1] + (end[1] - start[1]) * i / steps)
            time.sleep(0.02)
        self.mouse_event("up", *end)

    def clear_field(self) -> None:
        self._fresh = True
