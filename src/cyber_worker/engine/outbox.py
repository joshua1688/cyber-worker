"""发往聊天软件的队列（outbox）：每个机器人一条，自己排队自己发，一个平台慢、连不上或者在传大视频，不拖住别的。

没送到的（连不上、平台嫌太勤）留在队头，过一会儿再发，后面的跟着等，先后不乱；已经发出去一部分的不重发，免得重复。"""
from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from typing import Any

from cyber_worker.engine.ports.notify import NotifyError, RateLimited, Unreached

WAITS = (3.0, 10.0, 30.0, 60.0)  # 没送到：第几次隔多久再试，之后一直按最后一个
KEEP = 2 * 3600.0                # 一条最多留这么久，再晚发出去也没用了
LIMITED_MOST = 5                 # 平台嫌太勤的最多再试几次
LIMITED_MORE = 1.0               # 比平台说的多等这么久


def is_dot(what: object) -> bool:
    """状态消息跳点那种小改动：过了就过了，不重发，重启前也不用等它。"""
    return bool(getattr(what, "dot", False))


class _Lane:
    def __init__(self) -> None:
        self.items: queue.Queue = queue.Queue()
        self.busy = False     # 正在发一条
        self.waiting = False  # 没送到，等着再试


class Outbox:
    """send(bot, what, target, run_id)：真的发一条，出错抛 NotifyError；alive(bot id)：这个机器人还在不在。"""

    def __init__(self, send: Callable[..., None], alive: Callable[[str], bool], failed: Callable[[str, str], None]) -> None:
        self._send, self._alive, self._failed = send, alive, failed
        self._lanes: dict[str, _Lane] = {}
        self._lock = threading.Lock()

    def put(self, bot: Any, what: object, target: str = "", run_id: str = "") -> None:
        with self._lock:
            lane = self._lanes.get(bot.id)
            if lane is None:
                lane = self._lanes[bot.id] = _Lane()
                threading.Thread(target=self._drain, args=(lane,), daemon=True, name="notify-send").start()
            lane.items.put((bot, what, target, run_id))

    def sending(self) -> bool:
        """还有消息在发、排着队。连不上、只是在等网络的不算：不知道要等多久。"""
        with self._lock:
            lanes = list(self._lanes.values())
        for lane in lanes:
            with lane.items.mutex:
                queued = any(not is_dot(item[1]) for item in lane.items.queue)
            if not lane.waiting and (lane.busy or queued):
                return True
        return False

    def _drain(self, lane: _Lane) -> None:
        while True:
            bot, what, target, run_id = lane.items.get()
            lane.busy = not is_dot(what)
            try:
                self._deliver(lane, bot, what, target, run_id)
            except Exception as e:  # noqa: BLE001 —— 一条出错不影响后面的
                self._failed(bot.id, str(e) if isinstance(e, NotifyError) else f"{type(e).__name__}: {e}")
            finally:
                lane.busy = lane.waiting = False

    def _deliver(self, lane: _Lane, bot: Any, what: object, target: str, run_id: str) -> None:
        began, tries, limited = time.monotonic(), 0, 0
        while True:
            try:
                return self._send(bot, what, target, run_id)
            except (Unreached, RateLimited) as e:
                slow = isinstance(e, RateLimited)
                limited += slow
                if is_dot(what) or e.partial or limited > LIMITED_MOST or time.monotonic() - began > KEEP:
                    raise
                if not tries and not slow:  # 第一次没送到就让设置页看得见，不等两小时
                    self._failed(bot.id, str(e))
                wait = e.retry_after + LIMITED_MORE if isinstance(e, RateLimited) else WAITS[min(tries, len(WAITS) - 1)]
            tries += 1
            lane.waiting = not slow
            time.sleep(wait)
            if not self._alive(bot.id):  # 等的时候机器人被删了
                return
            lane.waiting = False
