"""手机自己熄了屏，但盯着的应用来了新通知：点亮看一眼（没设密码的才行），看完由系统到点自己熄。

用户按电源键锁的不碰；设了密码的解不开，也不碰。没有通知也隔 PEEK_EVERY 看一次：有的应用停在聊天页时不发通知。
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable

from cyber_worker.automation.io.android import adb as device_adb
from cyber_worker.automation.io.android import keyguard
from cyber_worker.automation.io.android.adb import Adb, AdbError

PEEK_EVERY = 600.0  # 秒
POWER_BUTTON = "power_button"  # 上次熄屏的原因：用户按的电源键
NOTICES = "dumpsys notification | grep -E 'NotificationRecord|mUpdateTimeMs'"
RECORD = re.compile(r"NotificationRecord\(.*?pkg=(\S+)")
UPDATED = re.compile(r"mUpdateTimeMs=(\d+)")


def newest_notice(out: str, package: str) -> int:
    """这个应用最近一条通知的时间（设备上的毫秒）；没有是 0。"""
    newest, mine = 0, False
    for line in out.splitlines():
        if found := RECORD.search(line):
            mine = found.group(1) == package
        elif mine and (at := UPDATED.search(line)):
            newest = max(newest, int(at.group(1)))
    return newest


class Peek:
    def __init__(self, connect: Callable[[str], Adb | None] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._connect, self._clock = connect or self._device, clock
        self._seen: dict[tuple[str, str], int] = {}    # 看到过的最新通知
        self._last: dict[tuple[str, str], float] = {}  # 上次点亮的时间

    @staticmethod
    def _device(serial: str) -> Adb | None:
        exe = device_adb.find_adb()
        return Adb(exe, serial) if exe else None

    def wants(self, serial: str, package: str) -> bool:
        """现在熄着屏，值得点亮看一眼吗。"""
        dev = self._connect(serial)
        if dev is None:
            return False
        try:
            now = keyguard.state(dev)
            if now is None or now.awake or now.secure:
                return False
            if f"mLastSleepReason={POWER_BUTTON}" in dev.shell("dumpsys power | grep mLastSleepReason", check=False):
                return False
            key = (serial, package)
            at = newest_notice(dev.shell(NOTICES, check=False), package)
        except AdbError:
            return False
        last = self._last.setdefault(key, self._clock())
        return at > self._seen.get(key, 0) or self._clock() - last >= PEEK_EVERY

    def wake(self, serial: str, package: str) -> bool:
        """值得看就点亮、解开。返回现在能不能看了。"""
        if not self.wants(serial, package):
            return False
        dev, key = self._connect(serial), (serial, package)
        assert dev is not None
        try:
            self._seen[key] = newest_notice(dev.shell(NOTICES, check=False), package)
            self._last[key] = self._clock()
            return keyguard.unlock(dev) == ""
        except AdbError:
            return False
