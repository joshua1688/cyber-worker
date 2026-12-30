"""读长内容时怎么知道到底了：以「再滚一下，内容不变」为准。

界面自己报了到底（触屏应用报还能不能往下滚，电脑窗口看滚动条），滚一下核实就够；不报的要连着两下不变。
到底常会接着加载下一批，所以报了到底先停一下再看一眼。"""
from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import suppress

from cyber_worker.automation.agent.base import LiveError

BAR_END = 0.998    # 滚动条到这里算到头
BAR_MOVED = 0.98   # 这次读的时候滚动条在这之前停过，才信它：里面另有一块在滚的页面，外面的滚动条一直不动
LOAD_GRACE = 1.0   # 到底以后等这么久，看有没有接着加载出来
POLL = 0.2


SAME = 0.25        # 核实那一下以后，新出现的字不到这么多：是倒计时、轮播在变，不是滚出了新内容


def unchanged(before: dict, after: dict) -> bool:
    """滚了一下，内容还是那些。"""
    had = set(before.values())
    fresh = [t for t in after.values() if t not in had]
    return len(fresh) <= SAME * len(after)


class ListEnd:
    """一次读长内容用一个。where：滚动条在哪（0–1，从读的方向算起），读不到是 None。
    wait_loading：这一屏写着「加载中」就等它加载完，等过了是 True。"""

    def __init__(self, driver, direction: str, where: Callable[[], float | None], sleep: Callable[[float], object],
                 wait_loading: Callable[[dict], bool] = lambda _: False):
        self.wait_loading = wait_loading
        self.driver, self.direction, self.where, self.sleep = driver, direction, where, sleep
        self.moved = False  # 滚动条在没到头的地方停过
        self.grew = 0       # 报了到底、又变了的次数：一直在变的（轮播、倒计时）不能没完

    def _at_end(self) -> bool:
        with suppress(LiveError, AttributeError):
            if self.driver.at_edge(self.direction):
                return True
        at = self.where()
        if at is not None and at < BAR_MOVED:
            self.moved = True
        return at is not None and self.moved and at >= BAR_END

    def reached(self, seen: dict) -> dict | None:
        """到底了返回最后这一屏；没到底、又加载出新的了返回 None（调用方照常往下滚）。"""
        if not self._at_end():
            return None
        loading, until = getattr(self.driver, "loading", None), time.monotonic() + LOAD_GRACE
        while time.monotonic() < until:
            self.sleep(POLL)
            if (callable(loading) and loading()) or not self._at_end():
                return None
        now = dict(self.driver.elements())
        if self.wait_loading(now):  # 网慢的时候下一批要好几秒才来
            if not self._at_end():
                return None
            now = dict(self.driver.elements())
        if now != seen and self.grew < 2:
            self.grew += 1
            return None
        return now
