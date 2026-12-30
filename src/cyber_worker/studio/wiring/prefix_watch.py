"""盯着每件事开头都一样的那段（工具 + 不变的系统提示）：空闲时它变了，就趁空重新预热。

改了人格、记了新东西、多了分析过的视频，这段都会变；模型服务差一个字就整段重读（60 秒上下），
不先读好，就轮到用户派下一件事时等。"""
from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from contextlib import suppress

from cyber_worker.engine.planner import Situation, tool_specs
from cyber_worker.engine.planner.conversation import static_system

EVERY = 20.0  # 隔这么久看一眼


def mark_of(s: Situation) -> str:
    text = static_system(s) + json.dumps(tool_specs(s), ensure_ascii=False)
    return hashlib.sha1(text.encode()).hexdigest()[:12]


class PrefixWatch:
    def __init__(self, now: Callable[[], Situation | None], working: Callable[[], bool], rewarm: Callable[[], object]) -> None:
        self._now, self._working, self._rewarm = now, working, rewarm
        self.read = ""     # 模型服务手里那份：最近一次预热、提问用的
        self._last = ""    # 上一眼看到的

    def note(self, s: Situation) -> None:
        self.read = mark_of(s)

    def look(self) -> bool:
        """看一眼；变了、而且两眼看到的一样（不是正改到一半）才预热。返回预热了没有。"""
        if self._working():
            return False
        s = self._now()
        if s is None:
            return False
        mark, before = mark_of(s), self._last
        self._last = mark
        if not self.read or mark == self.read or mark != before:
            return False
        self.read = mark  # 连不上也只试这一次，不一直催
        self._rewarm()
        return True

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.wait(EVERY):
            with suppress(Exception):  # 只是提前读好，看不成就算了
                self.look()
