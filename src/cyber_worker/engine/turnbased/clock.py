"""这一步能想多久：从画面上认出倒计时（每秒减一的那个数），减掉动手要的时间，剩下的给搜索。

不认具体游戏：喂进来的是「画面上的数字 + 它在哪（随便什么能当键的位置标记）」，
同一个位置上的数按真实时间往下减（差不多一秒少一）就是倒计时。
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable
from dataclasses import dataclass

TICK_SLACK = 1.5  # 减少的量和过去的秒数差这么多以内算「跟着时间走」
FORGET = 3.0  # 这么久没再看到这个倒计时：不算了（换人了、消失了）
MAX_VALUE = 300  # 再大的数不像倒计时（分数、金币）
SHARE = 0.6  # 剩下的时间拿这么多来想，其余留作余量
FLOOR = 0.2  # 再急也想这么久（快速走法也要时间）


@dataclass
class _Seen:
    value: int
    at: float


class Countdown:
    """喂每次看到的数字，认出哪个是倒计时、现在还剩几秒。"""

    def __init__(self) -> None:
        self._last: dict[Hashable, _Seen] = {}
        self._ticking: dict[Hashable, _Seen] = {}

    def see(self, numbers: Iterable[tuple[Hashable, int]], now: float) -> None:
        for key, value in numbers:
            if not 0 <= value <= MAX_VALUE:
                continue
            before = self._last.get(key)
            if before is None or value != before.value:
                self._last[key] = _Seen(value, now)
            if before is None or value == before.value:
                continue  # 第一次看到，或同一秒里又看了一眼（倒计时记的是第一次看到这个数的时间）
            drop, passed = before.value - value, now - before.at
            if drop > 0 and abs(drop - passed) <= TICK_SLACK:
                self._ticking[key] = _Seen(value, now)
            else:
                self._ticking.pop(key, None)  # 跳着变（分数、张数）或者重新开始

    def remaining(self, now: float) -> float | None:
        """最近还在走的那个倒计时还剩几秒；没有就 None。"""
        live = [s for s in self._ticking.values() if now - s.at <= FORGET]
        if not live:
            return None
        s = min(live, key=lambda s: s.value - (now - s.at))
        return max(0.0, s.value - (now - s.at))


def think_budget(remaining: float | None, act: float, default: float) -> float:
    """能想几秒：没有倒计时就用默认；有就把动手要的时间留出来，剩下的拿一部分想，不超过默认的两倍。"""
    if remaining is None:
        return default
    spare = remaining - act
    return max(FLOOR, min(2 * default, spare * SHARE))
