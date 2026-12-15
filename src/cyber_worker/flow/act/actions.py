"""指针动作：照 W3C WebDriver Actions 的模型（Appium / Selenium 也用这一套）。

一个手势 = 一串基本动作：按下（PointerDown）、移动（PointerMove，带时长）、抬起（PointerUp）、停顿（Pause）。
指针分三类（pointerType）：mouse / pen / touch。手势本身不管平台，由各平台的 PointerSink 把它发成系统事件。
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

MOUSE, PEN, TOUCH = "mouse", "pen", "touch"
POINTER_TYPES = (MOUSE, PEN, TOUCH)
LEFT, MIDDLE, RIGHT = 0, 1, 2  # W3C 的按钮编号

Point = tuple[float, float]


@dataclass(frozen=True)
class PointerDown:
    button: int = LEFT


@dataclass(frozen=True)
class PointerUp:
    button: int = LEFT


@dataclass(frozen=True)
class PointerMove:
    """duration 秒以后指针在 (x, y)：拟人化的轨迹已经一小段一小段地给出来了，这里不再插值。"""
    x: float
    y: float
    duration: float = 0.0


@dataclass(frozen=True)
class Pause:
    duration: float


Action = PointerDown | PointerUp | PointerMove | Pause


@dataclass
class PointerSequence:
    """一个指针输入源的一串动作。"""
    pointer_type: str = TOUCH
    actions: list[Action] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.pointer_type not in POINTER_TYPES:
            raise ValueError(f"pointer_type 只能是 {POINTER_TYPES}")

    def points(self) -> list[Point]:
        return [(a.x, a.y) for a in self.actions if isinstance(a, PointerMove)]


class PointerSink(Protocol):
    """平台驱动：把按下、移动、抬起发成系统事件。pressed = 移动时有没有按着（拖动）。"""

    def down(self, point: Point, button: int) -> None: ...

    def move(self, point: Point, pressed: bool) -> None: ...

    def up(self, point: Point, button: int) -> None: ...


def perform(seq: PointerSequence, sink: PointerSink, sleep: Callable[[float], None] = time.sleep) -> None:
    """照顺序执行。按下以后出了错也会抬起，不留下一直按着的指针。"""
    at: Point | None = None
    held: set[int] = set()
    try:
        for a in seq.actions:
            if isinstance(a, Pause):
                sleep(a.duration)
            elif isinstance(a, PointerMove):
                if a.duration > 0:
                    sleep(a.duration)
                at = (a.x, a.y)
                sink.move(at, bool(held))
            elif at is None:
                raise ValueError("按下、抬起之前要先 PointerMove 到一个位置")
            elif isinstance(a, PointerDown):
                sink.down(at, a.button)
                held.add(a.button)
            else:
                sink.up(at, a.button)
                held.discard(a.button)
    finally:
        for button in list(held):
            if at is not None:
                sink.up(at, button)
