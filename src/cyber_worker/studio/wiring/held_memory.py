"""固定提示里的那份记忆（prompt prefix snapshot）：记了新东西不马上换，换一个字模型服务就把几万字整段重读（60 秒上下）。

- 新记的：先跟着每件事自己的消息走，马上算数；闲够 IDLE 秒再并进固定那份，趁空读好。
- 改掉、删掉的：固定那份立刻换。用户不要的不能还留在提示里。
"""
from __future__ import annotations

import time
from collections.abc import Callable, Sequence

IDLE = 600.0
NEW_MAX = 12  # 攒了这么多条就不等了


class HeldMemory:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._held: tuple[str, ...] | None = None
        self._asked = clock()

    def asked(self) -> None:
        """又问了一次模型：从现在起重新算闲了多久。"""
        self._asked = self._clock()

    def split(self, shown: Sequence[str], stored: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """（固定那份，新记的）。shown：现在该带的几条；stored：还存着的全部，带不下、轮换出去的不算删掉。"""
        shown = tuple(shown)
        held, kept = self._held, set(stored)
        new = tuple(x for x in shown if x not in set(held or ()))
        if held is None or any(x not in kept for x in held) or len(new) > NEW_MAX \
                or (held != shown and self._clock() - self._asked >= IDLE):
            self._held, new = shown, ()
        return self._held or (), new
