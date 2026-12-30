"""一次请求的用时和词元数，每条线程各记各的：几个帮手共用一个客户端同时在问，写在一处会互相盖掉。"""
from __future__ import annotations

import threading


class ThreadStats:
    """给模型客户端加一个 stats：读写的都是当前线程最近那一问的。"""

    def __init__(self) -> None:
        self._stats = threading.local()

    @property
    def stats(self) -> dict:
        if not hasattr(self._stats, "row"):
            self._stats.row = {}
        return self._stats.row

    @stats.setter
    def stats(self, row: dict) -> None:
        self._stats.row = row
