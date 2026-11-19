"""macOS 的直播场景源（scene source）：一块专用虚拟屏（16:9）+ 屏上的只读场景窗口（WKWebView 打开工作室的 /scene），
ScreenCaptureKit 抓这块屏，帧给录像和推流。用户的屏幕和游戏所在的虚拟屏都不进画面。"""
from __future__ import annotations

import subprocess
import time
from collections.abc import Callable

from .mac_live import SERIAL, MacVirtualDisplay

SIZE = 1920, 1080
READY_WAIT = 12  # 场景窗口铺上去、页面画出来最多等几秒
SCENE_SERIAL = SERIAL + 0x100  # 场景屏自己的序列号：不和帮手的虚拟屏（SERIAL 起）抢序号、抢位置


class MacSceneSource:
    """launch(display_id) → 场景窗口进程或 None（还没编好）。"""

    def __init__(self, launch: Callable[[int], subprocess.Popen | None], size: tuple[int, int] | None = SIZE,
                 serial: int | None = SCENE_SERIAL):
        """size / serial：推流的场景固定 16:9、用自己的序列号；帮手录像的场景和它干活的屏一样大，序号从帮手的序号段取。"""
        self._launch, self._size, self._serial = launch, size, serial
        self._display: MacVirtualDisplay | None = None
        self._proc: subprocess.Popen | None = None

    def start(self) -> bool:
        display = MacVirtualDisplay()
        display.start(self._size, self._serial)  # 开屏时自己会保持原有显示器的排列（mac_live.keep_arrangement）
        proc = self._launch(display._id)
        if proc is None:
            display.stop()
            return False
        self._display, self._proc = display, proc
        first = display.frame_at()
        deadline = time.monotonic() + READY_WAIT
        while time.monotonic() < deadline and proc.poll() is None:  # 窗口铺上去以后画面才会变：等到有新帧
            if display.frame_at() > first + 1.0:
                break
            time.sleep(0.1)
        if proc.poll() is not None:
            self.stop()
            return False
        return True

    def frame(self) -> bytes | None:
        return self._display.frame() if self._display is not None else None

    def frame_at(self) -> float:
        return self._display.frame_at() if self._display is not None else 0.0

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
        display, self._display = self._display, None
        if display is not None:
            display.stop()
