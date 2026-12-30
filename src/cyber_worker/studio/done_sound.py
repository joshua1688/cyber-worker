"""做完一件事的提示音（completion cue）：工作室自己放，不靠网页——网页可能没在看，或者没被点过、浏览器不让它出声。

看得见的页面能出声时由它放（和涨修为的动画对得上），它会先说一声；等 GRACE 秒没有页面说要放，这里就放。
有页面正在放视频时都不响。
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

GRACE = 1.5  # 页面 0.6 秒后来领修为：多等一会儿再判断它放不放
NEAR = 5.0  # 刚响过这么久以内，页面动画就不再响一次


class DoneSound:
    def __init__(self, play: Callable[[], None], allowed: Callable[[], bool]) -> None:
        self._play, self._allowed = play, allowed
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._rang = float("-inf")

    def done(self) -> None:
        """做成了一件。等着的时候又做成一件：并成一声。"""
        with self._lock:
            if self._timer is not None or not self._allowed():
                return
            self._timer = threading.Timer(GRACE, self._ring)
            self._timer.daemon = True
            self._timer.start()

    def hold(self) -> None:
        """有页面自己会放，或者正在放视频：这里不响。"""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def just_rang(self) -> bool:
        with self._lock:
            return time.monotonic() - self._rang < NEAR

    def _ring(self) -> None:
        with self._lock:
            if self._timer is not threading.current_thread():  # 取消和到点撞在一起：以取消为准
                return
            self._timer = None
            self._rang = time.monotonic()
        self._play()
