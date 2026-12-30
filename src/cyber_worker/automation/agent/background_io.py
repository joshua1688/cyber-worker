"""回放工作流时把鼠标键盘换成发给虚拟屏上程序的事件，不动你的鼠标。"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import numpy as np

from cyber_worker.automation.agent.base import (
    Target,
)
from cyber_worker.automation.io.base import CalibrationError, WindowGeometry

MOVE_TIME = 0.12  # 先告诉页面目标在哪，光标滑过去这么久，到位了才真的按（「显示操作效果」关着时）


DOUBLE_SEC = 2.0  # 回放时同一个位置连着两下算双击（两下之间有等待，这里放宽）


class Gate:
    """回放的闸门：你用着电脑也不打断（走的是后台，不抢鼠标键盘），只听「停下」和急停。"""

    def __init__(self, cancelled: threading.Event, cancel_error: type[Exception]) -> None:
        self._cancelled, self._error = cancelled, cancel_error

    def check(self) -> None:
        if self._cancelled.is_set():
            raise self._error("已停下")


class BackgroundIO:
    """回放器用的「屏幕」：不动真实鼠标键盘，点击、打字都变成操作目标程序的控件。工作流本身不用改。
    现在只会点击和打字；别的动作（拖动、按键…）明确报错，不假装做了。"""

    def __init__(self, target: Target, on_aim: Callable[[float, float], float | None], on_press: Callable[[], None],
                 on_type: Callable[[str], None] = lambda ch: None, sleep: Callable[[float], None] = time.sleep,
                 on_key: Callable[[str], None] = lambda combo: None) -> None:
        self._target, self._on_aim, self._on_press, self._on_type = target, on_aim, on_press, on_type
        self._on_key = on_key
        self._down: str | None = None  # 按住的是哪个键
        self._mods: list[str] = []  # 工作流里按住的修饰键（Ctrl+点击）
        self._last_click: tuple[tuple[float, float], float] | None = None
        self._sleep = sleep
        self._at = (0.0, 0.0)

    def _go(self, at: tuple[float, float], plain: float = 0.0) -> None:
        """告诉页面要去哪，等光标游到（on_aim 返回要等的秒数；没返回就等 plain）。"""
        wait = self._on_aim(*at)
        self._sleep(plain if wait is None else wait)

    def calibrate(self, window, avoid=()) -> WindowGeometry:
        return self._target.geometry()

    locate_window = calibrate

    def capture(self, geo: WindowGeometry) -> np.ndarray:
        return self._target.capture()

    def mouse_position(self) -> tuple[float, float]:
        return self._at

    def move_mouse(self, x: float, y: float) -> None:
        self._at = (x, y)
        if self._down:  # 按住时移动：拖动的路上
            self._need("mouse_event")("drag", x, y, self._down)

    def _need(self, name: str):
        """这个程序不支持的动作明确报错，不假装做了。"""
        found = getattr(self._target, name, None)
        if found is None:
            raise CalibrationError(f"这个程序的回放不支持这个动作（{name}）")
        return found

    def click(self, button: str) -> None:
        at, last = self._at, self._last_click
        if last and last[0] == at and time.monotonic() - last[1] < DOUBLE_SEC:  # 工作流里的双击：紧接着的第二下
            self._need("click_at")(*at, button, 2, tuple(self._mods))
            self._on_press()
            self._last_click = None
            return
        if button != "left" or self._mods:
            click_at = self._need("click_at")
        self._go(at, MOVE_TIME)
        if button == "left" and not self._mods:
            self._target.press_at(*at)
        else:
            click_at(*at, button, 1, tuple(self._mods))
        self._on_press()
        self._last_click = (self._at, time.monotonic())

    def type_char(self, ch: str) -> None:
        self._target.type_char(ch)
        self._on_type(ch)  # 真的打出去了才告诉页面，和点击一样

    def press_combo(self, combo: str) -> None:
        press = getattr(self._target, "press_key", None)
        if press is None:
            raise CalibrationError("虚拟屏回放现在只会点击和打字，这个程序不支持按键")
        self._on_key(combo)
        press(combo)

    def clear_field(self) -> None:
        clear = getattr(self._target, "clear_field", None)
        if clear:
            clear()

    def effect(self, kind: str, **_kw) -> None:
        if kind == "hover":  # 工作流里的悬停：让程序收到鼠标移动
            self._go(self._at)
            self._need("hover_at")(*self._at)

    def scroll(self, dy: int, dx: int = 0) -> None:
        self._go(self._at)
        self._need("scroll_at")(*self._at, -dy, -dx)  # 工作流里正数向下；系统的滚轮事件正数向上

    def mouse_down(self, button: str = "left") -> None:
        self._go(self._at)
        self._need("mouse_event")("down", *self._at, button)
        self._down = button

    def mouse_up(self, button: str = "left") -> None:
        self._need("mouse_event")("up", *self._at, button)
        self._down = None

    def key_down(self, key: str) -> None:
        self._mods.append(key)

    def key_up(self, key: str) -> None:
        if key in self._mods:
            self._mods.remove(key)

    def __getattr__(self, name: str):
        def refuse(*_a, **_k):
            raise CalibrationError(f"虚拟屏回放现在只会点击和打字，还不支持这个动作（{name}）")

        return refuse
