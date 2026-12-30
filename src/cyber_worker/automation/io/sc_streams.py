"""正在跑的抓屏流（ScreenCaptureKit）：进程退出前统一停掉。

抓屏流的回调跑在系统的派发线程上；解释器已经在收尾时再来一帧，那个线程拿不到 GIL 就把整个进程弄崩（退出时的崩溃报告）。
所以在 atexit 里先把每个还开着的流停掉、等它停稳，解释器才往下收尾。
"""

from __future__ import annotations

import atexit
import threading
import time
import weakref
from contextlib import suppress

_OPEN: weakref.WeakSet = weakref.WeakSet()
_LOCK = threading.Lock()
SETTLE = 0.1  # 都停了以后再等一下：已经排进派发队列的最后几帧先送完


def track(owner) -> None:
    """owner 有 stop()：开流以后登记，退出时会叫它。"""
    with _LOCK:
        _OPEN.add(owner)


def untrack(owner) -> None:
    with _LOCK:
        _OPEN.discard(owner)


@atexit.register
def stop_all() -> None:
    with _LOCK:
        owners = list(_OPEN)
        _OPEN.clear()
    for owner in owners:
        with suppress(Exception):
            owner.stop()
    if owners:
        time.sleep(SETTLE)
