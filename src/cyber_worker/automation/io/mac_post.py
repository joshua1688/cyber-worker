"""macOS：把鼠标事件只发给一个后台程序的一个窗口，不动你的鼠标，不抢前台。

公开的 CGEventPostToPid 发的事件，网页内容（WebKit）收不到按下、拖动（实测长按、滑动都没反应）。
这里走 SkyLight 的按进程发送，并按网页认的样子准备：
1. 只给目标程序发一条「获得焦点」的记录，让它的窗口在它自己那里成为活动窗口（不升到最前，前台程序不变；
   不给前台程序发「失去焦点」，否则你正在打的字会丢）；
2. 手势开始前在起点发一次移动，再在屏幕外 (-1, -1) 按一下：网页要先有过一次真人操作才认后面的按下；
3. 每个事件写明窗口号、进程号、手势阶段、同一手势的编号和窗口里的位置（macOS 27 起按窗口内坐标解释）。
私有接口找不到就退回公开接口（照旧写窗口号），只是网页内容可能收不到。
"""

from __future__ import annotations

import ctypes
import platform
import time
from dataclasses import dataclass
from typing import ClassVar

import objc
import Quartz

FOCUS_SETTLE = 0.05  # 发完焦点记录，等程序处理完再发鼠标
PRIMER_GAP = 0.1  # 屏幕外那一下之后，等一下再发真的按下
# 按住拖、长按要等更久：屏幕外那一下在网页里会晚约 0.45 秒冒出一个 (-1, -1) 的移动（实测），
# 插进拖动中间，网页就把拖到的位置算成 -1、指针也丢了（滑块拖了不动）。等它先到再按下；单点一下早做完了，不受影响
HOLD_PRIMER_GAP = 0.6
OFF_SCREEN = (-1.0, -1.0)

# 鼠标事件的整数字段（CGEventField 编号）
F_PHASE, F_CLICK_STATE, F_BUTTON, F_SUBTYPE = 0, 1, 3, 7
F_PID, F_WINDOW, F_GESTURE = 40, 51, 58
F_UNDER, F_UNDER_CAN_HANDLE = 91, 92
PHASE_MOVE, PHASE_PRIMER_DOWN, PHASE_PRIMER_UP, PHASE_GESTURE = 2, 1, 2, 3
SUBTYPE_PLAIN, SUBTYPE_TOUCH = 0, 3


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


@dataclass
class _Sky:
    post: object
    set_field: object
    set_location: object
    post_record: object
    psn_of: object


def _load() -> _Sky | None:
    try:
        sky = ctypes.CDLL("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight")
        services = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        post, set_field = sky.SLEventPostToPid, sky.SLEventSetIntegerValueField
        set_location, post_record, psn_of = sky.CGEventSetWindowLocation, sky.SLPSPostEventRecordTo, services.GetProcessForPID
    except (OSError, AttributeError):
        return None
    post.argtypes = [ctypes.c_int, ctypes.c_void_p]
    set_field.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64]
    set_location.argtypes = [ctypes.c_void_p, _Point]
    post_record.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    post_record.restype = ctypes.c_int32
    psn_of.argtypes = [ctypes.c_int, ctypes.c_void_p]
    psn_of.restype = ctypes.c_int32
    return _Sky(post, set_field, set_location, post_record, psn_of)


_sky: _Sky | bool | None = False  # False = 还没找过


def sky() -> _Sky | None:
    global _sky
    if _sky is False:
        _sky = _load()
    return _sky


def window_local() -> bool:
    """macOS 27 起，事件里写的位置按窗口内坐标解释；之前按屏幕坐标。"""
    try:
        return int(platform.mac_ver()[0].split(".")[0]) >= 27
    except ValueError:
        return False


def focus_record(window: int) -> bytes:
    record = bytearray(0xF8)
    record[0x04] = 0xF8
    record[0x08] = 0x0D
    record[0x3C:0x40] = window.to_bytes(4, "little")
    record[0x8A] = 0x01  # 获得焦点
    return bytes(record)


def stamps(pid: int, window: int, phase: int, subtype: int, state: int, button: int, gesture: int) -> dict[int, int]:
    return {F_PHASE: phase, F_CLICK_STATE: state, F_BUTTON: button, F_SUBTYPE: subtype, F_PID: pid,
            F_WINDOW: window, F_UNDER: window, F_UNDER_CAN_HANDLE: window, F_GESTURE: gesture}


def stamp_location(point: tuple[float, float], origin: tuple[float, float], local: bool) -> tuple[float, float]:
    if point == OFF_SCREEN or not local:
        return point
    return point[0] - origin[0], point[1] - origin[1]


class Gesture:
    """发给一个窗口的一串鼠标事件。window：系统窗口号；origin：窗口左上角的屏幕坐标。"""

    def __init__(self, pid: int, window: int, origin: tuple[float, float]) -> None:
        self.pid, self.window, self.origin = pid, window, origin
        self.id = time.time_ns() % 1_000_000_000
        self.local = window_local()
        self.source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)

    def focus(self) -> bool:
        """让这个窗口在它自己的程序里成为活动窗口，不升到最前。"""
        s = sky()
        if s is None or not self.window:
            return False
        psn = ctypes.create_string_buffer(8)
        if s.psn_of(self.pid, psn) != 0:
            return False
        ok = s.post_record(psn, focus_record(self.window)) == 0
        time.sleep(FOCUS_SETTLE)
        return ok

    def send(self, kind: int, point: tuple[float, float], *, phase: int = PHASE_GESTURE, subtype: int = SUBTYPE_PLAIN,
             state: int = 1, button: int = Quartz.kCGMouseButtonLeft, flags: int = 0) -> None:
        event = Quartz.CGEventCreateMouseEvent(self.source, kind, point, button)
        if flags:
            Quartz.CGEventSetFlags(event, flags)
        s = sky()
        fields = stamps(self.pid, self.window, phase, subtype, state, button, self.id)
        if s is None:  # 退回公开接口：只写公开的字段
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, state)
            if self.window:
                Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventWindowUnderMousePointer, self.window)
                Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventWindowUnderMousePointerThatCanHandleThisEvent,
                                                   self.window)
            Quartz.CGEventPostToPid(self.pid, event)
            return
        ptr = objc.pyobjc_id(event)
        for field, value in fields.items():
            s.set_field(ptr, field, value)
        s.set_location(ptr, _Point(*stamp_location(point, self.origin, self.local)))
        s.post(self.pid, ptr)

    def prime(self, point: tuple[float, float], settle: float = PRIMER_GAP) -> None:
        """手势开始前：起点发一次移动，再在屏幕外按一下，等 settle 秒再发真的按下。"""
        self.send(Quartz.kCGEventMouseMoved, point, phase=PHASE_MOVE, subtype=SUBTYPE_TOUCH, state=0)
        time.sleep(0.015)
        self.send(Quartz.kCGEventLeftMouseDown, OFF_SCREEN, phase=PHASE_PRIMER_DOWN, subtype=SUBTYPE_TOUCH)
        self.send(Quartz.kCGEventLeftMouseUp, OFF_SCREEN, phase=PHASE_PRIMER_UP, subtype=SUBTYPE_TOUCH)
        time.sleep(settle)

    def move(self, point: tuple[float, float]) -> None:
        self.send(Quartz.kCGEventMouseMoved, point, phase=PHASE_MOVE, subtype=SUBTYPE_TOUCH, state=0)

    def wheel(self, point: tuple[float, float], dy: int, dx: int = 0, pixels: bool = False) -> None:
        """在这一点滚滚轮（按行；pixels=True 按像素，触控板那样滚得准）。
        先在那里发一次移动（网页按指针下面是哪一块决定滚谁，网页里的小滚动框也滚得到），
        再发滚轮，和按下、拖动一样写明窗口号、进程号、窗口里的位置。"""
        self.move(point)
        time.sleep(0.015)
        unit = Quartz.kCGScrollEventUnitPixel if pixels else Quartz.kCGScrollEventUnitLine
        event = Quartz.CGEventCreateScrollWheelEvent(self.source, unit, 2, dy, dx)
        s = sky()
        if s is None:  # 退回公开接口
            Quartz.CGEventSetLocation(event, point)
            Quartz.CGEventPostToPid(self.pid, event)
            return
        ptr = objc.pyobjc_id(event)
        for field, value in {F_PID: self.pid, F_WINDOW: self.window, F_UNDER: self.window,
                             F_UNDER_CAN_HANDLE: self.window}.items():
            s.set_field(ptr, field, value)
        s.set_location(ptr, _Point(*stamp_location(point, self.origin, self.local)))
        s.post(self.pid, ptr)


class GestureSink:
    """把 automation/act/actions 的指针动作串发成这个窗口的鼠标事件（W3C 的 PointerSink）。
    按下前照惯例先垫一下（prime），程序才认成同一个手势；按着移动发拖动，没按着发移动。"""

    BUTTONS: ClassVar[dict] = {0: (Quartz.kCGMouseButtonLeft, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp,
                   Quartz.kCGEventLeftMouseDragged),
               1: (Quartz.kCGMouseButtonCenter, Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp,
                   Quartz.kCGEventOtherMouseDragged),
               2: (Quartz.kCGMouseButtonRight, Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp,
                   Quartz.kCGEventRightMouseDragged)}

    def __init__(self, gesture: Gesture, primer: float = HOLD_PRIMER_GAP) -> None:
        self.g, self.primer, self.primed, self.button, self.clicks = gesture, primer, False, 0, 0

    def down(self, point: tuple[float, float], button: int) -> None:
        if not self.primed:
            self.g.focus()
            self.g.prime(point, self.primer)
            self.primed = True
        self.button, self.clicks = button, self.clicks + 1
        code, kind, _, _ = self.BUTTONS[button]
        self.g.send(kind, point, state=self.clicks, button=code)

    def move(self, point: tuple[float, float], pressed: bool) -> None:
        if pressed:
            code, _, _, kind = self.BUTTONS[self.button]
            self.g.send(kind, point, button=code)
        elif self.primed:
            self.g.move(point)

    def up(self, point: tuple[float, float], button: int) -> None:
        code, _, kind, _ = self.BUTTONS[button]
        self.g.send(kind, point, state=self.clicks, button=code)
