"""恢复出厂设置：网页上点了「清空并重置」，由桌面外壳（cover/desktop.swift）来做。

数据正被后台用着，后台自己清不干净，也收不回系统权限。所以这里只记下「要重置」，外壳来取现状时告诉它：
它停掉后台，把数据移到废纸篓，收回权限，再把自己重新打开。从源码运行的只移数据，代码和签名证书不动。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

SHELL_GONE = 12.0  # 秒：外壳最慢每 5 秒来一次，这么久没来就是没开着
LEAD = 1.5         # 秒：点了以后过一会儿才交给外壳，让网页先换到「正在重置」那一页


class FactoryReset:
    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self._seen: float | None = None
        self._asked: float | None = None

    def poll(self) -> bool:
        """能做重置的外壳来问：现在要不要做。"""
        now = self.clock()
        self._seen = now
        return self._asked is not None and now - self._asked >= LEAD

    @property
    def asked(self) -> bool:
        return self._asked is not None

    def possible(self) -> bool:
        return self._seen is not None and self.clock() - self._seen < SHELL_GONE

    def ask(self) -> None:
        if not self.possible():
            raise ValueError("桌面应用没开着，重置不了：打开「赛博打工人」，再点一次")
        self._asked = self.clock()


def size(folder: Path) -> int:
    """数据一共占多少字节；数的时候被删掉的文件跳过。"""
    total = 0
    for root, _, files in os.walk(folder):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total
