"""做成一件事记修为：账本（当天给了多少、哪件事做了几次、用过哪些程序）和还没交给页面的几笔，存在 state.db。

修为本身记在人格里（浏览器那份副本是页面写的），所以这里只算、只排队：页面领走（claim）时再加上、放吃经验的动画。
页面没开着时做成的事，下次打开页面时一起领。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import date

from cyber_worker.engine import growth
from cyber_worker.studio.done_sound import DoneSound

PENDING_MAX = 50  # 一直没开页面：最多攒这么多笔


class TaskXp:
    def __init__(self, store, publish: Callable[[dict], None] = lambda e: None,
                 sound: DoneSound | None = None) -> None:
        self.store, self._publish, self.sound = store, publish, sound
        self._lock = threading.Lock()

    def _state(self) -> dict:
        got = self.store.load() if self.store is not None else []
        return dict(got[0]) if got else {}

    def earn(self, work: growth.Work, text: str, run: str = "") -> dict | None:
        """算这件事给多少、记下一笔等页面领；没做什么事（纯查询）返回 None。run = 哪件事，经验珠从它「做完」那一行飞出来。"""
        with self._lock:
            state = self._state()
            got, ledger = growth.award(work, text, state.get("ledger") or {}, date.today().isoformat())
            if got is None:
                return None
            xp = got.to_dict()
            if got.points:
                pending = [*(state.get("pending") or []), {**xp, "what": text[:40], "run": run, "at": time.time()}]
                state["pending"] = pending[-PENDING_MAX:]
            state["ledger"] = ledger
            if self.store is not None:
                self.store.save([state])
        self._publish({"type": "task_done"})  # 正在放视频的页面回一声，提示音就不响
        if self.sound is not None:
            self.sound.done()
        if got.points:
            self._publish({"type": "xp", **xp})
        return xp

    def claim(self) -> list[dict]:
        """页面领走还没加上的几笔（一次只给一个页面，几个标签页不会重复加）。"""
        with self._lock:
            state = self._state()
            pending = state.pop("pending", None) or []
            if pending and self.store is not None:
                self.store.save([state])
        return pending
