"""夜间免打扰的值守：到点、恢复时告诉页面，时段里让助手正在用的程序不出声。"""
from __future__ import annotations

import sys
import threading
from collections.abc import Callable

from cyber_worker.automation import program_audio
from cyber_worker.automation.program_mute import ProgramMute
from cyber_worker.automation.runner import Runner
from cyber_worker.engine.quiet_hours import QuietHours

TICK = 0.25  # 秒：多久对一次。程序一开就可能出声，要跟得紧


def workflow_pids(runner: Runner) -> set[int]:
    """正在执行的工作流操作的是哪个程序。"""
    window = runner.window
    pid = program_audio.owner_pid(window.handle) if window is not None else 0
    return {pid} if pid else set()


class QuietWatch:
    def __init__(self, quiet: QuietHours, mute: ProgramMute, programs: Callable[[], set[int]],
                 changed: Callable[[], object]) -> None:
        self._quiet, self._mute, self._programs, self._changed = quiet, mute, programs, changed
        self._was = quiet.active()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="quiet-hours")
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2)
        self._mute.close()

    def check(self) -> None:
        now = self._quiet.active()
        self._mute.apply(self._programs() if now else set())
        if now != self._was:
            self._was = now
            self._changed()

    def _run(self) -> None:
        while not self._stop.wait(TICK):
            try:
                self.check()
            except Exception as e:  # noqa: BLE001 —— 程序刚关掉之类：下一轮再对
                print(f"夜间免打扰：{type(e).__name__}: {e}", file=sys.stderr)
