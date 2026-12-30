"""让助手正在用的程序不从喇叭出声（夜间免打扰）：开一条只录不放的声音，录下来的丢掉。
程序本身照常播放，录像、推流、语音识别各有各的收音，照样收得到。目前只有 macOS 做得到。"""
from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any

RETRY = 30.0  # 秒：没开成（没给录系统声音的权限之类）隔多久再试


def _tap(helper: Path, pids: Iterable[int]) -> Any:
    from cyber_worker.automation.io.mac.process_audio import ProcessAudioTap
    return ProcessAudioTap(helper, pids, None, muted=True)


class ProgramMute:
    def __init__(self, helper: Callable[[], Path | None], open_tap: Callable[[Path, Iterable[int]], Any] = _tap,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._helper, self._open, self._clock = helper, open_tap, clock
        self._tap: Any = None
        self._retry_at = float("-inf")
        self._lock = threading.Lock()

    def apply(self, pids: set[int]) -> None:
        """现在该静音的是这些程序；空的 = 都恢复出声。隔一会儿叫一次，名单变了跟着换。"""
        with self._lock:
            if self._tap is not None and (not pids or self._tap.ended):
                self._stop()
            if not pids:
                return
            if self._tap is not None:
                self._tap.follow(pids)
                return
            helper = self._helper()
            if helper is None or self._clock() < self._retry_at:
                return
            tap = self._open(helper, pids)
            if tap.start():
                self._tap = tap
            else:
                self._retry_at = self._clock() + RETRY
                print(f"免打扰没能让程序静音：{tap.error}", file=sys.stderr)

    def close(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        tap, self._tap = self._tap, None
        if tap is not None:
            with suppress(Exception):
                tap.stop()
