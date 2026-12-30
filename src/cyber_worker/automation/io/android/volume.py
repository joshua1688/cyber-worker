"""投屏时手机 / 平板的媒体音量跟着电脑音量走；投屏关了恢复原来的音量。

投屏开着时设备自己的喇叭不响，声音转到电脑上放；传过来的声音大小跟着设备的媒体音量（实测 8/25 比 25/25 小约 40 倍），
所以让设备音量跟着电脑音量，你只要调电脑这一个。电脑静音 = 设备音量 0。
"""
from __future__ import annotations

import re
import subprocess
from collections.abc import Callable

from cyber_worker.automation.io.android.adb import Adb, AdbError

MUSIC = 3  # AudioManager.STREAM_MUSIC
_READ = re.compile(r"volume is (\d+) in range \[(\d+)\.\.(\d+)\]")


def media_volume(adb: Adb) -> tuple[int, int, int] | None:
    """(现在, 最小, 最大)；读不到 None。"""
    try:
        out = adb.shell(f"cmd media_session volume --stream {MUSIC} --get", check=False)
    except AdbError:
        return None
    found = _READ.search(out)
    return (int(found[1]), int(found[2]), int(found[3])) if found else None


def set_media(adb: Adb, level: int) -> None:
    try:
        adb.shell(f"cmd media_session volume --stream {MUSIC} --set {level}", check=False)
    except AdbError:
        pass


def level_for(percent: float | None, low: int, high: int) -> int:
    """电脑音量（0–100，静音 None）换成设备的档位。"""
    if percent is None:
        return low
    return low + round(max(0.0, min(100.0, percent)) / 100 * (high - low))


def mac_volume() -> float | None:
    """电脑现在的输出音量（0–100）；静音 None。读不到当 100（不压低设备）。"""
    try:
        out = subprocess.run(["osascript", "-e", "get volume settings"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return 100.0
    if "output muted:true" in out:
        return None
    found = re.search(r"output volume:(\d+)", out)
    return float(found[1]) if found else 100.0


class VolumeFollower:
    """tick() 隔一会儿叫一次：电脑音量变了就把设备音量调成对应的档；restore() 调回投屏前的音量。"""

    def __init__(self, adb: Adb, read: Callable[[], float | None] = mac_volume):
        self.adb, self.read = adb, read
        self.before: int | None = None
        self.range: tuple[int, int] | None = None
        self.set: int | None = None

    def tick(self) -> None:
        if self.range is None:
            now = media_volume(self.adb)
            if now is None:
                return
            self.before, self.range = now[0], (now[1], now[2])
        level = level_for(self.read(), *self.range)
        if level != self.set:
            set_media(self.adb, level)
            self.set = level

    def restore(self) -> None:
        if self.before is not None and self.set is not None and self.set != self.before:
            set_media(self.adb, self.before)
            self.set = self.before
