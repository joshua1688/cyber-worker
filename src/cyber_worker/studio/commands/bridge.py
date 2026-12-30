"""页面命令的传输（request / acknowledge）：经 WebSocket 把命令发给打开着的页面，等页面做完回执。
每次带一个编号（idempotency key）：页面按编号只做一次，后台按编号只收第一个回执。没有页面回、超时就如实说。
"""
from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

ACK_WAIT = 3.0  # 等页面回执最多几秒
MOVE_WAIT = 12.0  # 页面说「先跳到能做的那一页」以后，等新页面加载完做好的上限
MISS_GRACE = 0.8  # 有标签页说「这一页做不了」以后，再等别的标签页这么久
NOT_FINISHED = "页面跳过去了，但没等到它做完：看一眼页面，没做成就再说一次"
NO_PAGE = "工作室的页面没开着，这个要在页面上做：打开浏览器里的工作室再说一次"


class NoPage(ValueError):
    """没有页面回执（页面没开着，或开着的页面不是做这件事的那一页）。"""


@dataclass
class _Slot:
    event: threading.Event = field(default_factory=threading.Event)
    ok: bool = False
    error: str = ""
    say: str = ""
    missed_at: float = 0.0  # 第一个说「这一页做不了」的时刻
    moved_at: float = 0.0  # 接下的页面开始跳转的时刻


class PageBridge:
    def __init__(self, publish: Callable[[dict], None], wait: float = ACK_WAIT) -> None:
        self._publish, self._wait = publish, wait
        self._lock = threading.Lock()
        self._pending: dict[str, _Slot] = {}

    def send(self, cid: str, args: dict, home: str = "") -> str:
        """发给页面、等回执；回页面说的一句（可能是空）。没回抛 NoPage，页面上出错抛 ValueError（说人话）。
        home：要给用户看的那一页；用户正看着的页面接下，不在那一页就自己跳过去再做（moving）。"""
        key = uuid.uuid4().hex
        slot = _Slot()
        with self._lock:
            self._pending[key] = slot
        try:
            self._publish({"type": "command", "key": key, "id": cid, "args": args, "home": home})
            if not self._wait_ack(slot, self._wait):
                if slot.moved_at:
                    raise ValueError(NOT_FINISHED)
                raise NoPage(NO_PAGE)
        finally:
            with self._lock:
                self._pending.pop(key, None)
        if not slot.ok:
            raise ValueError(slot.error or "页面上没做成")
        return slot.say

    @staticmethod
    def _wait_ack(slot: _Slot, wait: float) -> bool:
        """等回执；有标签页说做不了就只再等 MISS_GRACE（别的标签页能做的这时早该回了），有页面在跳转就等到 MOVE_WAIT。"""
        end = time.monotonic() + wait
        while not slot.event.is_set():
            now = time.monotonic()
            if slot.moved_at:
                stop = slot.moved_at + MOVE_WAIT
            else:
                stop = min(end, slot.missed_at + MISS_GRACE) if slot.missed_at else end
            if now >= stop:
                return False
            slot.event.wait(min(0.05, stop - now))
        return True

    def miss(self, key: str) -> None:
        """一个标签页收到了，但它那一页没有这条命令的做法。"""
        with self._lock:
            slot = self._pending.get(key)
            if slot is not None and not slot.missed_at:
                slot.missed_at = time.monotonic()

    def moving(self, key: str) -> None:
        """用户正看着的那个标签页接下了，正在跳到能做的那一页：多等一会儿。"""
        with self._lock:
            slot = self._pending.get(key)
            if slot is not None and not slot.moved_at:
                slot.moved_at = time.monotonic()

    def ack(self, key: str, ok: bool, error: str = "", say: str = "") -> bool:
        """页面回执：第一个有效，后到的（另一个标签页）不算。返回这个编号是不是还在等。"""
        with self._lock:
            slot = self._pending.get(key)
            if slot is None or slot.event.is_set():
                return False
            slot.ok, slot.error, slot.say = ok, error, say
            slot.event.set()
        return True
