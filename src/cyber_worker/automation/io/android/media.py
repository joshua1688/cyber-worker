"""设备上正在放的媒体（音乐、视频、网页声音）：在不在放、暂停。按系统的媒体会话认，不管是哪个应用。"""
from __future__ import annotations

import re

from cyber_worker.automation.io.android.adb import Adb

_PLAYING = re.compile(r"state=PlaybackState\s*\{state=(?:PLAYING\(3\)|3\b)")  # 新旧系统两种写法
WAIT = 4.0  # 秒：问一次最多等这么久


def is_playing(adb: Adb) -> bool:
    return bool(_PLAYING.search(adb.shell("dumpsys media_session", timeout=WAIT, check=False)))


def pause(adb: Adb) -> None:
    adb.shell("cmd media_session dispatch pause", timeout=WAIT, check=False)
