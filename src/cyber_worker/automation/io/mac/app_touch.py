"""触屏窗口（借进直播窗的投屏手机 / 平板）：指针类型是 touch，按手指的样子操作。

哪个窗口是触屏由 pointer_type() 说（W3C 的 pointerType），不看具体是什么设备；
手势是通用的（automation/act/gestures 生成指针动作串），这里只把它交给 GestureSink 发出去。
点、长按、拖、划都是手指触摸，滚动换成手指划；打字、按键也直接发给设备（返回、回桌面、最近任务是设备上的键）。
滚轮、右键 / 中键、悬停在触屏上不存在，拒绝。
"""
from __future__ import annotations

import random
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from cyber_worker.automation.act import gestures, human, multi_touch
from cyber_worker.automation.act.actions import (
    LEFT,
    MOUSE,
    TOUCH,
    PointerSequence,
    PointerSink,
    contacts,
    perform,
    perform_together,
)
from cyber_worker.automation.io.android import adb as device_adb
from cyber_worker.automation.io.android import device as device_actions
from cyber_worker.automation.io.android import frame as device_frame
from cyber_worker.automation.io.android import keyguard, mirror, scroll_area, ui_tree
from cyber_worker.automation.io.android import touch as device_touch
from cyber_worker.automation.io.android.adb import connected_device, label_of
from cyber_worker.automation.io.mac import ax, device_shell, programs
from cyber_worker.automation.io.mac_post import GestureSink
from cyber_worker.automation.live import LiveError
from cyber_worker.automation.locator.text import normalize

TOUCH_NAMES = frozenset({programs.MOBILE})  # programs.SHOWN_NAMES 里是触屏的窗口名字
PAGE = gestures.PAGE
UNPLUGGED = "照实告诉用户，请用户看一下设备有没有用数据线接着、USB 调试开着"
DEVICE_KEYS = ("返回按 back 键，回桌面按 home 键，看最近用过的应用按 recent 键，"
               "屏幕黑着按 wakeup 键点亮，锁屏没设密码按 menu 键解开；手指划屏用 swipe；打字照常用 type")

_RNG = random.Random()
_BUTTON_AT = {"click_with": 1, "click_at": 2, "mouse_event": 3}  # 这些方法第几个参数是哪个键

AREA_STREAK = 25.0  # 秒：一下接一下滚的时候，找过的滚动区域用这么久再重新问（手机忙时问一次能等十秒）
AREA_FRESH = 1.0  # 秒：刚找过的滚动区域这么久内接着用（光标先过去、再划，是同一下）
DEVICE_READ_BACK, DEVICE_SHOWN = 0.8, 60  # 写完最多等多少秒对上；对不上时最多说几个字
PLACED = 3.0  # 点：投屏窗口离该在的位置和大小都不超过这么多，就算已经摆好


Rect = tuple[float, float, float, float]


def _arg(a: tuple, k: dict, i: int, name: str, default):
    return k[name] if name in k else (a[i] if len(a) > i else default)


class TouchMixin:
    """MacApp 的一部分（mixin）：触屏窗口上的操作。"""

    _seen: dict[str, Any]
    _input: Any
    _win: Any
    hand: human.HandProfile
    move_to: Callable[..., Any]
    resize: Callable[..., Any]
    _center: Callable[..., tuple[float, float]]
    _gesture_at: Callable[..., Any]
    on_op: Callable[[str, dict], None] | None
    _device_windows: Callable[..., Any]
    _on_window: Callable[..., Rect]
    _streak = False  # 正在按距离一下接一下地滚（读长内容）
    _area_seen: tuple | None = None  # （方向和位置, 什么时候, 找到的滚动区域）

    def pointer_type(self) -> str:
        """现在操作的窗口用哪种指针：touch（投屏的手机 / 平板）或 mouse。"""
        now = getattr(self, "_now", None) or {}
        if now.get("borrowed") and programs.shown_name(now["app"]) in TOUCH_NAMES:
            return TOUCH
        return MOUSE

    def touch(self) -> bool:
        return self.pointer_type() == TOUCH

    def device_serial(self) -> str:
        """借进来的投屏窗口是哪台设备（借的时候记下的编号）；空的 = 没给编号（只接一台或用户选过的那台）。"""
        return str((getattr(self, "_now", None) or {}).get("serial") or "")

    def device_label(self) -> str:
        """借进来的这台设备给人看的叫法（「平板（vivo Pad3 Pro）」）。"""
        return label_of(*connected_device(self.device_serial()))

    def device_system(self) -> str:
        """这台设备的系统：「安卓 17」；读不到是空的。"""
        exe = device_adb.find_adb()
        serial = self.device_serial() or device_adb.chosen(device_adb.connected_devices())
        release = device_adb.Adb(exe, serial).prop("ro.build.version.release") if exe is not None and serial else ""
        return f"安卓 {release}" if release else ""

    dress_screen: tuple[float, float, float, float] | None = None  # 要借手机 / 平板时设：投屏一开就摆在这块屏上

    def mirror_plan(self, serial: str) -> tuple[tuple[float, float, float, float] | None, Callable[[int], None] | None]:
        """自己开投屏前先算好：窗口一出来就在虚拟屏上的最终位置和大小，进程一起来外壳就开上，
        录像里不会先看到一个没外壳、放错地方的窗口再慢慢摆。读不到设备就 (None, None)，照老办法开了再摆。"""
        if self.dress_screen is None:
            return None, None
        try:
            channel = device_touch.shared(serial)
            natural = channel.natural_size()
        except device_touch.TouchError:
            return None, None
        kind = connected_device(serial)[0] or "手机"
        rect = device_frame.fit(self.dress_screen, natural, kind, device_adb.landscape(serial))
        early = device_shell.prepare(natural, kind, rect, (str(channel.adb.exe), serial))  # 外壳先画好，窗口出来就带着
        return rect, early.attach

    def dress(self, screen: tuple[float, float, float, float]) -> None:
        """借进来的手机 / 平板：按 android.frame.fit 摆到虚拟屏上（菜单栏和输入条之间，同一台设备横竖一样大），
        外面套上设备外壳（外壳跟着投屏活：还给你以后在你的桌面上也在，设备转方向、窗口挪走都由外壳小进程跟着）。读不到设备就照原样放着。"""
        now = getattr(self, "_now", None) or {}
        try:
            channel = device_touch.shared(self.device_serial())
            natural = channel.natural_size()
        except device_touch.TouchError:
            return
        kind = connected_device(channel.adb.serial)[0] or "手机"
        win = ax.frame_of(self._win) if self._win is not None else None
        landscape = win is not None and device_touch.oriented(win, natural)[0] > device_touch.oriented(win, natural)[1]
        x, y, w, h = device_frame.fit(screen, natural, kind, landscape)
        if win is None or max(abs(a - b) for a, b in zip(win, (x, y, w, h))) > PLACED:  # 开的时候已经摆好就不动
            # 先搬上虚拟屏再改大小（不在你的屏幕上改）。直接搬到最终位置：已经开着的外壳看到窗口不在这儿就会摆回来，
            # 搬去别处会和它互相拉扯，被当成搬不动
            self.move_to(x, y)
            try:
                self.resize(w, h)
            except LiveError:
                pass
            self.move_to(x, y)
        if now:
            device_shell.ensure(int(now["pid"]), natural, kind, (str(channel.adb.exe), channel.adb.serial))

    def unlock_device(self) -> str:
        """借进来以后：点亮屏幕、解开没设密码的锁屏。返回还要用户做的事（设了密码），没有就是空的。"""
        try:
            todo = keyguard.unlock(device_touch.shared(self.device_serial()).adb)
        except device_touch.TouchError:
            return ""
        if not todo:
            self.darken_device()
        return todo

    def darken_device(self) -> None:
        """一件事开始用投屏时关掉设备自己的屏幕：投屏只在刚开时关一次，中途被点亮（按了电源键）就一直亮着。
        只在开始时关：做事中途用户拿起来看，不抢着关。"""
        if self.touch() and mirror.keeps_dark(int((getattr(self, "_now", None) or {}).get("pid") or 0)):
            with suppress(device_touch.TouchError):
                device_touch.shared(self.device_serial()).screen_off()

    def device_note(self) -> str:
        """设备锁着、屏幕黑着、通知面板盖着：告诉模型，不让它看着画面猜。"""
        if not self.touch():
            return ""
        try:
            now = keyguard.state(device_touch.shared(self.device_serial()).adb)
        except device_touch.TouchError:
            return ""
        return now.note() if now is not None else ""

    def touch_gate(self, name: str, kind: str, a: tuple, k: dict) -> Callable[[], None] | None:
        """在触屏上做这一下之前：打字、按键返回改发给设备的做法（代替原来的方法）；不该做的说清楚为什么并拒绝。"""
        if name == "type_char":
            return lambda: self._device(lambda dev: dev.text(str(_arg(a, k, 0, "ch", ""))))
        if name == "insert_text":  # 长文字一次发过去：设备上按行粘贴
            return lambda: self._device(lambda dev: dev.text(str(_arg(a, k, 0, "text", ""))))
        if name in ("tap", "press_key", "hold_key"):
            key = str(_arg(a, k, 0, "key", ""))
            found = device_touch.device_key(key)
            if found is None:
                raise LiveError(f"设备上没有「{key}」这个键", DEVICE_KEYS)
            hold = float(_arg(a, k, 1, "seconds", 0.0) or 0.0) if name == "hold_key" else 0.0
            return lambda: self._device(lambda dev: dev.key(*found, hold=hold))
        if kind == "hover":
            raise LiveError("触屏上没有悬停，直接点")
        if name in _BUTTON_AT and str(_arg(a, k, _BUTTON_AT[name], "button", "left")) != "left":
            raise LiveError("触屏上只能用手指点（左键）", DEVICE_KEYS)
        return None

    def _device_keeps_text(self) -> None:
        """设备上接着框里原来的字写，不替换。"""
        with suppress(device_touch.TouchError):
            device_touch.shared(self.device_serial()).replaces = None

    def device_read_back(self, text: str) -> str | None:
        """设备上写完对一遍：框里没有这段字、或者写重了，返回框里现在的内容；对得上、读不到返回 None。"""
        want, deadline = normalize(text), time.monotonic() + DEVICE_READ_BACK
        while want:
            try:
                now = ui_tree.client(device_touch.shared(self.device_serial()).adb).focused_text()
            except device_touch.TouchError:
                return None
            if now is None or (want in normalize(now) and normalize(now) != want * 2):
                return None
            if time.monotonic() > deadline:
                return " ".join(now.split())[:DEVICE_SHOWN]
            time.sleep(0.05)
        return None

    def caret_rect(self) -> Rect | None:
        """刚打完字时输入光标在屏幕上的位置（宽是 0）；程序不报就是 None。"""
        if self.touch():
            with suppress(LiveError, device_touch.TouchError):
                sink = self._device_sink()
                box = ui_tree.client(sink.channel.adb).caret
                return self._on_window(box, sink) if box else None
            return None
        return ax.caret_rect(self._input) if self._input is not None else None

    def _device(self, do: Callable[[device_touch.TouchChannel], None]) -> None:
        """发给设备；投屏窗口没有能读的输入框，打完的字不在这边回读。"""
        self._input = None
        try:
            do(device_touch.shared(self.device_serial()))
        except device_touch.TouchError as e:
            raise LiveError(str(e), UNPLUGGED) from e

    def _show_contacts(self, seqs: list[PointerSequence]) -> None:
        """把这个手势的触点报出去：直播窗、录像照真实轨迹画手指。"""
        if self.on_op is not None:
            with suppress(Exception):  # 只是给人看的，出错不影响操作
                self.on_op("touch", {"contacts": contacts(seqs)})

    def perform_pointer(self, seq: PointerSequence) -> None:
        """把一串指针动作发到起点所在的窗口。触屏窗口直接发给设备（窗口在虚拟显示器上时投屏软件只认真鼠标）。"""
        points = seq.points()
        if not points:
            return
        if self.touch():
            try:
                sink = self._device_sink()
                self._show_contacts([seq])
                perform(seq, sink)
            except device_touch.TouchError as e:
                raise LiveError(str(e), UNPLUGGED) from e
            return
        g = self._gesture_at(*points[0])
        if g is None:
            raise LiveError("找不到要操作的窗口")
        perform(seq, GestureSink(g))

    def swipe(self, direction: str, points: float, ref: str | None = None, fling: bool = False,
              rush: bool = False) -> None:
        """手指划：内容往 direction 那边走 points 点（往下看 = 手指往上划）。
        fling = 快划（刷下一条、翻页），短快地甩、靠惯性走；rush = 用力甩一下（一路划到头时一下接一下）；
        否则慢慢拖到位（要精确挪多少时），太远分几下。"""
        win = ax.frame_of(self._win) if self._win is not None else None
        if win is None or points <= 0:
            return
        at = self._center(ref) if ref else None
        avoid: tuple[Rect, ...] = ()
        if self.touch():
            win, avoid = self.swipe_area(direction, at)
            found = self._scroll_area(direction, at)
            low = found[3] if found else None  # 上面被视频占着、只露出一点的列表：从它身上起手
            # ref 只说滚哪一块；平常起手在那块里顺手的地方，不从它身上起
            at = (low[0] + low[2] / 2, low[1] + low[3] / 2) if low is not None and low[3] < win[3] / 2 else None
        self.perform_pointer(gestures.scroll_swipes(direction, points, win, _RNG, self.hand, at, self.pointer_type(),
                                                    fling=fling, avoid=avoid, rush=rush))

    def swipe_area(self, direction: str, at: tuple[float, float] | None = None) -> tuple[Rect, tuple[Rect, ...]]:
        """手指在屏幕上的哪块里划、里面哪些地方不能起手：能往这个方向滚的那块控件；
        读不到控件的应用（游戏、自己画界面的）是整个设备画面。"""
        found = self._scroll_area(direction, at)
        if found is not None:
            return found[0], found[1]
        whole = self.touch_area()
        if whole is None:
            raise LiveError("找不到要操作的窗口")
        return whole, ()

    def _scroll_area(self, direction: str, at: tuple[float, float] | None = None
                     ) -> tuple[Rect, tuple[Rect, ...], bool, Rect | None] | None:
        vertical = direction in ("up", "down")
        key = (vertical, at)
        now, seen = time.monotonic(), self._area_seen if self._area_seen and self._area_seen[0] == key else None
        if seen and now - seen[1] < AREA_FRESH:
            return seen[2]
        if seen and self._streak and now - seen[1] < AREA_STREAK:  # 一屏接一屏地读：滚的还是那一块
            return seen[2]
        result = None
        got = self._device_windows()
        if got is None and seen and self._streak:  # 手机正忙没答上来：照刚才那块，不换成整个画面
            result = seen[2]
        if got is not None:
            windows, sink = got
            x, y, w, h = sink.rect
            px = ((at[0] - x) / w * sink.size[0], (at[1] - y) / h * sink.size[1]) if at else None
            found = scroll_area.find(windows, sink.size, vertical, px)
            if found is None and px is not None:
                found = scroll_area.find(windows, sink.size, vertical)
            if found is not None:
                result = (self._on_window(found.box, sink), tuple(self._on_window(b, sink) for b in found.avoid), found.system,
                          self._on_window(found.start, sink) if found.start else None)
        self._area_seen = (key, time.monotonic(), result)
        return result

    def at_edge(self, direction: str) -> bool:
        """主要内容已经在顶上（up）、底下（down）：应用自己报的；没报是 False。"""
        got = self._device_windows() if self.touch() else None
        return got is not None and scroll_area.ended(got[0], got[1].size, direction)

    def _finger_room(self, direction: str, start: tuple[float, float] | None) -> Rect:
        """手指划一下按哪块算：说了从哪起手就是整个画面（起手点是画面的比例）；没说就在能往这边滚的那块里。
        锁屏、通知面板用整个画面：要从屏幕下方往上划。"""
        whole = self._finger_area()
        found = self._scroll_area(direction) if start is None else None
        return found[0] if found and not found[2] else whole

    def _finger_area(self) -> tuple[float, float, float, float]:
        if not self.touch():
            raise LiveError("手指的动作只在手机 / 平板上能用；电脑上的窗口用 scroll、drag")
        return self._device_sink().rect

    def finger_point(self, direction: str, start: tuple[float, float] | None = None) -> tuple[float, float]:
        """这一划从屏幕上哪一点起手（光标先过去）。"""
        return gestures.finger_start(direction, self._finger_room(direction, start), start)

    def finger_swipe(self, direction: str, start: tuple[float, float] | None = None, length: float | None = None) -> None:
        """手指往 direction 快划一下；start、length 是设备画面的比例（0–1），不写用默认。"""
        self.perform_pointer(gestures.finger_swipe(direction, self._finger_room(direction, start), _RNG, self.hand, start, length,
                                                   self.pointer_type()))

    def device_point(self, at: tuple[float, float]) -> tuple[float, float]:
        """设备画面的比例（0–1）→ 屏幕上的点。"""
        x, y, w, h = self._finger_area()
        return x + w * at[0], y + h * at[1]

    def touch_gesture(self, kind: str, at: tuple[float, float], *, to: tuple[float, float] | None = None, scale: float = 2.0,
                      degrees: float = 90.0, direction: str = "up", fingers: int = 2, times: int = 1) -> None:
        """多指手势和长按拖动；at、to 是屏幕上的点。"""
        area = self._finger_area()
        if kind == "hold_drag" and to is not None:
            self.perform_pointer(multi_touch.hold_drag(at, to, _RNG, self.hand))
            return
        if kind == "pinch":
            together = multi_touch.pinch(at, scale, area, _RNG)
        elif kind == "rotate":
            together = multi_touch.rotate(at, degrees, area, _RNG)
        elif kind == "multi_swipe":
            together = multi_touch.multi_swipe(direction, fingers, area, _RNG)
        elif kind == "hold_tap" and to is not None:
            together = multi_touch.hold_tap(at, to, times, _RNG)
        else:
            raise LiveError(f"不会做「{kind}」这个手势")
        try:
            pointers: list[tuple[PointerSequence, PointerSink]] = [(seq, self._device_sink(n)) for n, seq in enumerate(together)]
            self._show_contacts(together)
            perform_together(pointers)
        except device_touch.TouchError as e:
            raise LiveError(str(e), UNPLUGGED) from e

    def device_action(self, action: str, app: str = "", again: bool = False) -> str:
        """设备上的固定动作（android.device）。返回打开的应用名，别的动作是空的。"""
        if not self.touch():
            raise LiveError("device 只在手机 / 平板上能用；电脑上的程序用 open")
        try:
            dev = device_touch.shared(self.device_serial()).adb
            if action == "open_app":
                return device_actions.open_app(dev, app, again=again)
            if action in device_actions.PANELS:
                device_actions.panel(dev, action)
            else:
                device_actions.rotate(dev, action)
            return ""
        except device_touch.TouchError as e:
            raise LiveError(str(e), UNPLUGGED) from e
        except device_actions.DeviceActionError as e:
            raise LiveError(str(e)) from e

    def pages_open(self, app: str) -> int:
        """刚打开的应用里叠着几页：多于 1 是停在上次没关的那一页。读不出算 1。"""
        with suppress(device_touch.TouchError, device_actions.DeviceActionError):
            return device_actions.pages_open(device_touch.shared(self.device_serial()).adb, app)
        return 1

    def restore_device(self, serial: str) -> None:
        """还设备：转屏设置放回原样。设备拔掉了就算了。"""
        try:
            ui_tree.close(serial)
            device_actions.restore_rotation(device_touch.shared(serial).adb)
        except (device_touch.TouchError, device_adb.AdbError):
            pass

    def stroke(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        """按下、沿拟人轨迹走、抬起：一个手势，手指一路不离开屏幕（拖动也是它）。"""
        self.perform_pointer(gestures.swipe(start, end, _RNG, self.hand, self.pointer_type()))

    def touch_tap(self, x: float, y: float, count: int = 1, hold: float | None = None) -> None:
        """手指点一下（count 2 = 双击，hold = 长按秒数）。"""
        self.perform_pointer(gestures.tap((x, y), _RNG, TOUCH, count, LEFT, hold))

    def touch_finger(self, kind: str, x: float, y: float) -> None:
        """按下 / 按着走 / 抬起，一步一步来（长按、沿路径拖用）。"""
        sink = self._device_sink()
        try:
            {"down": sink.down, "up": sink.up}.get(kind, lambda p, _b: sink.move(p, True))((x, y), LEFT)
        except device_touch.TouchError as e:
            raise LiveError(str(e), UNPLUGGED) from e

    def touch_area(self) -> tuple[float, float, float, float] | None:
        """触屏的画面在屏幕上的框（不含外壳、标题栏）；电脑窗口是 None。"""
        if not self.touch():
            return None
        with suppress(LiveError):
            return self._device_sink().rect
        return ax.frame_of(self._win) if self._win is not None else None  # 设备一时连不上：按整个窗口算

    def _device_sink(self, finger: int = 0) -> device_touch.DeviceSink:
        win = ax.frame_of(self._win) if self._win is not None else None
        if win is None:
            raise LiveError("找不到要操作的窗口")
        try:
            return device_touch.DeviceSink(device_touch.shared(self.device_serial()), win, finger)
        except device_touch.TouchError as e:
            raise LiveError(str(e), UNPLUGGED) from e
