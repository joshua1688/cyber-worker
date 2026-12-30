"""夜间免打扰：每天一段时间里不从喇叭出声。所有会出声的地方都问 active()，时段怎么算只写在这里。"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
from typing import Protocol


class Setting(Protocol):
    quiet_hours: bool
    quiet_from: str  # HH:MM
    quiet_to: str


def within(start: time, end: time, now: time) -> bool:
    """now 在不在 start 到 end 之间（含开头、不含结尾）。结尾比开头早 = 跨到第二天；两头一样 = 全天。"""
    if start < end:
        return start <= now < end
    return now >= start or now < end


class QuietHours:
    def __init__(self, setting: Callable[[], Setting], clock: Callable[[], datetime] = datetime.now) -> None:
        self._setting, self._clock = setting, clock

    def active(self) -> bool:
        s = self._setting()
        return s.quiet_hours and within(time.fromisoformat(s.quiet_from), time.fromisoformat(s.quiet_to),
                                        self._clock().time())

    def until(self) -> str:
        """正在免打扰：到几点恢复；没在免打扰是空的。"""
        return self._setting().quiet_to if self.active() else ""
