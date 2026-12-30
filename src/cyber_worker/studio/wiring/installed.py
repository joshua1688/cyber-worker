"""接着的设备上装了哪些应用：每日小任务挑任务、助手决定用设备上的应用还是网页版时看。
取的地方每秒、每一步都来问，所以在后台读，只交上一次的结果。"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Generic, TypeVar

from cyber_worker.automation.io.android import adb as device_adb
from cyber_worker.automation.io.android import overview
from cyber_worker.automation.io.android.adb import Adb, AdbError

REFRESH = 60.0  # 秒：隔多久重新读一次（用户可能刚装上、刚删掉）
T = TypeVar("T")


def read_packages() -> frozenset[str] | None:
    """所有接着的设备合在一起；没接、有一台没读到是 None（不知道）。"""
    exe, found = device_adb.find_adb(), device_adb.connected_devices()
    if exe is None or not found:
        return None
    try:
        each = [Adb(exe, serial).packages() for serial, _, _ in found]
    except AdbError:
        return None
    return frozenset().union(*each) if all(each) else None


def read_names() -> tuple[str, ...]:
    """每台一条：「手机（Pixel 6）：微信、QQ」，只写用户自己装的。没读到的不写。"""
    return tuple(f"{o.label}：{'、'.join(o.own) or '没有'}" for o in overview.read_all() if not o.problem)


class DeviceCache(Generic[T]):
    def __init__(self, label: Callable[[], str], read: Callable[[], T], empty: T,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """label：现在接着哪些设备（DeviceWatch.label），变了马上重新读；空的 = 没接，交 empty。"""
        self._label, self._read, self._empty, self._clock = label, read, empty, clock
        self._lock = threading.Lock()
        self._for, self._at, self._got = "", 0.0, empty
        self._reading: threading.Thread | None = None

    def __call__(self) -> T:
        label = self._label()
        with self._lock:
            if label != self._for:
                self._for, self._at, self._got = label, 0.0, self._empty
            stale = bool(label) and (not self._at or self._clock() - self._at > REFRESH)
            if stale and (self._reading is None or not self._reading.is_alive()):
                self._reading = threading.Thread(target=self._refresh, args=(label,), daemon=True, name="device-apps")
                self._reading.start()
            return self._got

    def _refresh(self, label: str) -> None:
        got = self._read()
        with self._lock:
            if label == self._for:
                self._got, self._at = got, self._clock()

    def wait(self) -> None:
        """等正在读的那次读完。"""
        if (t := self._reading) is not None:
            t.join()
