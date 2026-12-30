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


def _timeline(seq: PointerSequence) -> list[tuple[float, Action]]:
    """每个动作从手势开始算的时刻；停顿和移动的时长都算进去。"""
    t = 0.0
    out: list[tuple[float, Action]] = []
    for a in seq.actions:
        if isinstance(a, Pause):
            t += a.duration
            continue
        if isinstance(a, PointerMove):
            t += max(0.0, a.duration)
        out.append((t, a))
    return out


def perform_together(fingers: list[tuple[PointerSequence, PointerSink]], sleep: Callable[[float], None] = time.sleep) -> None:
    """几个指针同时动（多指手势）：每个指针一串动作、一个接收端，按同一条时间线合起来发。
    中途出错，还按着的都抬起。"""
    events = sorted(((t, n, i, a) for n, (seq, _) in enumerate(fingers) for i, (t, a) in enumerate(_timeline(seq))),
                    key=lambda e: e[:3])
    at: dict[int, Point] = {}
    held: dict[int, int] = {}
    now = 0.0
    try:
        for t, n, _, a in events:
            if t > now:
                sleep(t - now)
                now = t
            sink = fingers[n][1]
            if isinstance(a, PointerMove):
                at[n] = (a.x, a.y)
                sink.move(at[n], n in held)
            elif n not in at:
                raise ValueError("按下、抬起之前要先 PointerMove 到一个位置")
            elif isinstance(a, PointerDown):
                sink.down(at[n], a.button)
                held[n] = a.button
            elif isinstance(a, PointerUp):
                sink.up(at[n], a.button)
                held.pop(n, None)
    finally:
        for n, button in list(held.items()):
            fingers[n][1].up(at[n], button)


CONTACT_POINTS = 24  # 一个触点的轨迹最多留多少个点（给画面用，够顺就行）
Contact = list[tuple[float, float, float]]


def contacts(seqs: list[PointerSequence]) -> list[Contact]:
    """手势里的每个触点（一根手指从按下到抬起）：[(x, y, 从手势开始算的秒数), …]，画面照它画手指。"""
    out: list[Contact] = []
    for seq in seqs:
        gap = sum(a.duration for a in seq.actions if not isinstance(a, PointerDown | PointerUp)) / CONTACT_POINTS
        t, at = 0.0, None
        path: Contact | None = None
        for a in seq.actions:
            if isinstance(a, Pause):
                t += a.duration
                if path is not None and at is not None:  # 停着不动也留一个点：插值时不会慢慢飘过去
                    path.append((*at, t))
            elif isinstance(a, PointerMove):
                t += max(0.0, a.duration)
                at = (a.x, a.y)
                if path is not None and t - path[-1][2] >= gap:
                    path.append((*at, t))
            elif isinstance(a, PointerDown) and at is not None:
                path = [(*at, t)]
            elif isinstance(a, PointerUp) and path is not None and at is not None:
                out.append([*path, (*at, t)])
                path = None
    return out
