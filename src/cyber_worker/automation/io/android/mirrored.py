"""告诉设备上我们自己的手机 App「现在正投在电脑上」：全屏看视频时它就真的转屏，电脑上的外壳才跟着一起转。

记在设备的系统属性里（adb 能写、App 能读），写的是设备自己的时间，隔 BEAT 秒续一次：
线突然拔了、外壳进程没来得及收尾，过一会儿也自己失效，App 回到平时的样子。
"""
from __future__ import annotations

import time

from cyber_worker.automation.io.android.adb import Adb, AdbError

PROPERTY = "debug.cw.mirrored"  # 手机 App 的 Mirror.kt 读同一个
BEAT = 10.0  # 秒；App 那边超过 30 秒没续就不算


class MirroredFlag:
    def __init__(self, adb: Adb) -> None:
        self.adb, self.told = adb, float("-inf")

    def tick(self) -> None:
        if time.monotonic() - self.told >= BEAT:
            self.told = time.monotonic()
            self._set("$(date +%s)")

    def clear(self) -> None:
        self._set("0")

    def _set(self, value: str) -> None:
        try:
            self.adb.shell(f"setprop {PROPERTY} {value}", check=False)
        except AdbError:
            pass
