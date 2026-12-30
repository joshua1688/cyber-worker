"""一长列按钟点排的内容（车次、排片、日程），先跳到要的那个钟点，再从那里一屏屏读。

一次跳几屏，看一眼到几点了，按钟点变得多快估还差多远。看画面的办法（读控件、截图认字）由调用的给，这里只管往哪跳、跳多远。"""
from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from cyber_worker.automation.agent.clock_span import ClockSpan, in_order

JUMP_MAX = 4.0  # 一次最多跳看得见的这么多屏
JUMP_SURE = 0.8  # 按钟点涨得多快估还差几屏，只跳估出来的这么多，不跳过头
STUCK_JUMPS = 3  # 连着跳这么多次钟点都没有更近，才算不是按时间排的
SEEK_JUMPS = 30  # 找开头最多跳几次


class Sight(Protocol):
    """正在看的那一列。"""

    def text(self) -> str:
        """这一屏的字，一行一条。"""

    def move(self, way: str, screens: float) -> bool:
        """往 way 那头跳这么多屏；画面没动（到头了）是 False。"""

    def top(self) -> None:
        """回到最上面。"""


def seek(sight: Sight, clock: ClockSpan, share: float, check: Callable[[], None]) -> bool:
    """跳到要的那个钟点开头的地方：在前面就往下跳，在后面就往上跳。往下跳钟点没有变晚、往上跳没有变早（不是按时间排的），
    或者一个钟点也认不出：翻到最上面，照常从头读。share：往回找时一次走一屏的多少。返回是不是真到了开头。"""
    text, screens, before, stuck = sight.text(), 1.0, "", 0
    best = clock.middle(text)
    if best is None or clock.start is None or not in_order(text.splitlines()):  # 按用时、价格排的：跳了会漏掉最前面的
        sight.top()
        return True
    for _ in range(SEEK_JUMPS):
        way = "down" if clock.early(text) else "up" if clock.beyond(text) else ""
        if not way or (way == "down" and before == "up" and screens <= 1.0):  # 刚往上一屏就到了开头前面：从这里往下读正好
            return True
        if before and way != before:  # 跳过头了：一屏一屏往回找，不来回大跳
            screens, best, stuck = share, clock.middle(text), 0
        check()
        if not sight.move(way, screens) and not sight.move(way, share):  # 一下没划动不算到头，再划一下看
            return True
        text = sight.text()
        now = clock.middle(text)
        gone = (now - best) * (1 if way == "down" else -1) if best is not None and now is not None else 0
        if now is None or gone <= 0:  # 相邻几条的先后常有小颠倒：连着几次都没有更近才算不是按时间排的
            stuck, before = stuck + 1, way
            if stuck >= STUCK_JUMPS:
                sight.top()
                return True
            continue
        left = abs(clock.start - now) / (gone / (screens * (stuck + 1))) if not before or way == before else 0.0
        screens, before, best, stuck = min(JUMP_MAX, max(share, left * JUMP_SURE)), way, now, 0
    return False


class TreeSight:
    """从控件里看：只算看得见的那几条。"""

    def __init__(self, driver, ref: str | None, height: float, look: Callable[[], dict], settle: Callable[[dict], dict],
                 edge_moves: int) -> None:
        self.driver, self.ref, self.height, self.edge_moves = driver, ref, height, edge_moves
        self._look, self._settle = look, settle
        self.seen = look()

    def text(self) -> str:
        return "\n".join(self.seen.values())

    def move(self, way: str, screens: float) -> bool:
        jump = self.driver.scroll_by if screens <= 1.0 else getattr(self.driver, "fling_by", None) or self.driver.scroll_by
        before = list(self.seen.values())
        jump(way, self.height * screens, self.ref)
        self._settle(self.seen)
        self.seen = self._look()
        return list(self.seen.values()) != before

    def top(self) -> None:
        for _ in range(self.edge_moves):
            if not self.move("up", JUMP_MAX):
                return
