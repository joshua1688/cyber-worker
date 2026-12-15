"""触屏窗口（借进直播窗的投屏手机 / 平板）：指针类型是 touch，按手指的样子操作。

哪个窗口是触屏由 pointer_type() 说（W3C 的 pointerType），不看具体是什么设备；
手势是通用的（flow/act/gestures 生成指针动作串），这里只把它交给 GestureSink 发出去。
点、长按、拖、划都是手指触摸，滚动换成手指划；打字、按键也直接发给设备（返回、回桌面、最近任务是设备上的键）。
滚轮、右键 / 中键、悬停在触屏上不存在，拒绝。
"""
from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

from cyber_worker.flow.act import gestures, human
from cyber_worker.flow.act.actions import LEFT, MOUSE, TOUCH, PointerSequence, perform
from cyber_worker.flow.io.android import adb as device_adb
from cyber_worker.flow.io.android import frame as device_frame
from cyber_worker.flow.io.android import touch as device_touch
from cyber_worker.flow.io.android.adb import connected_device, label_of
from cyber_worker.flow.io.mac import ax, device_shell, programs
from cyber_worker.flow.io.mac_post import GestureSink
from cyber_worker.flow.live import LiveError

TOUCH_NAMES = frozenset({programs.MOBILE})  # programs.SHOWN_NAMES 里是触屏的窗口名字
PAGE = gestures.PAGE
UNPLUGGED = "照实告诉用户，请用户看一下设备有没有用数据线接着、USB 调试开着"
DEVICE_KEYS = ("返回按 back 键，回桌面按 home 键，看最近用过的应用按 recent 键，"
               "屏幕黑着按 wakeup 键点亮，锁屏没设密码按 menu 键解开；打字照常用 type")

_RNG = random.Random()
_BUTTON_AT = {"click_with": 1, "click_at": 2, "mouse_event": 3}  # 这些方法第几个参数是哪个键

PLACED = 3.0  # 点：投屏窗口离该在的位置和大小都不超过这么多，就算已经摆好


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
            self.move_to(screen[0] + 1, screen[1] + device_frame.MENU_BAR + 1)  # 先搬上虚拟屏，不在你的屏幕上改大小
            try:
                self.resize(w, h)
            except LiveError:
                pass
            self.move_to(x, y)
        if now:
            device_shell.ensure(int(now["pid"]), natural, kind, (str(channel.adb.exe), channel.adb.serial))

    def touch_gate(self, name: str, kind: str, a: tuple, k: dict) -> Callable[[], None] | None:
        """在触屏上做这一下之前：打字、按键返回改发给设备的做法（代替原来的方法）；不该做的说清楚为什么并拒绝。"""
        if name == "type_char":
            return lambda: self._device(lambda dev: dev.text(str(_arg(a, k, 0, "ch", ""))))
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

    def _device(self, do: Callable[[device_touch.TouchChannel], None]) -> None:
        """发给设备；投屏窗口没有能读的输入框，打完的字不在这边回读。"""
        self._input = None
        try:
            do(device_touch.shared(self.device_serial()))
        except device_touch.TouchError as e:
            raise LiveError(str(e), UNPLUGGED) from e

    def perform_pointer(self, seq: PointerSequence) -> None:
        """把一串指针动作发到起点所在的窗口。触屏窗口直接发给设备（窗口在虚拟显示器上时投屏软件只认真鼠标）。"""
        points = seq.points()
        if not points:
            return
        if self.touch():
            try:
                perform(seq, self._device_sink())
            except device_touch.TouchError as e:
                raise LiveError(str(e), UNPLUGGED) from e
            return
        g = self._gesture_at(*points[0])
        if g is None:
            raise LiveError("找不到要操作的窗口")
        perform(seq, GestureSink(g))

    def swipe(self, direction: str, points: float, ref: str | None = None, fling: bool = False) -> None:
        """手指划：内容往 direction 那边走 points 点（往下看 = 手指往上划）。
        fling = 快划（刷下一条、翻页），短快地甩、靠惯性走；否则慢慢拖到位（要精确挪多少时），太远分几下。"""
        win = ax.frame_of(self._win) if self._win is not None else None
        if win is None or points <= 0:
            return
        if self.touch():  # 只在设备画面里划（用户自己开的投屏窗口上面有标题栏）
            try:
                win = self._device_sink().rect
            except LiveError:
                pass
        at = self._center(ref) if ref else None
        self.perform_pointer(gestures.scroll_swipes(direction, points, win, _RNG, self.hand, at, self.pointer_type(),
                                                    fling=fling))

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

    def _device_sink(self) -> device_touch.DeviceSink:
        win = ax.frame_of(self._win) if self._win is not None else None
        if win is None:
            raise LiveError("找不到要操作的窗口")
        try:
            return device_touch.DeviceSink(device_touch.shared(self.device_serial()), win)
        except device_touch.TouchError as e:
            raise LiveError(str(e), UNPLUGGED) from e
