"""按区域订阅窗口的画面变化（监控用）：每个要盯的窗口开一路低帧率画面，变化落在关心的那块里才记下、叫醒监控。

不分平台的这一层只管「哪块变了」（`PixelChanges`）和「谁关心哪块」；画面从哪来由平台给（`open_frames`）：
macOS 用系统的窗口画面推流（ScreenCaptureKit，画面不动时系统不发帧），别的平台和推流起不来时退回定时截窗口自己的画面。
开不起来的监控 `state` 返回 None，监控照旧自己截图比。
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from cyber_worker.automation.vision.change import Box, PixelChanges, overlaps

OnFrame = Callable[[np.ndarray, float], None]  # 一帧（BGR，窗口自己的像素）和它到的时刻


class Frames(Protocol):
    def stop(self) -> None: ...


OpenFrames = Callable[[object, OnFrame], Frames | None]  # （窗口位置 WindowGeometry, 回调）→ 一路画面；开不了 None


@dataclass
class _Watch:
    window: object                     # WindowGeometry：handle 变了（窗口关了又开）就重开
    region: Box | None                 # 关心的那块（窗口里的点）；None = 整个窗口
    scale: float
    frames: Frames | None = None
    pixels: PixelChanges = field(default_factory=PixelChanges)
    dirty: bool = False
    began: float = field(default_factory=time.monotonic)


class WindowWatch:
    def __init__(self, open_frames: OpenFrames) -> None:
        self.open_frames = open_frames
        self.wake = threading.Event()  # 有监控关心的那块变了：监控循环别等满一轮
        self._watches: dict[str, _Watch] = {}
        self._lock = threading.Lock()

    def ensure(self, key: str, window, region: Box | None) -> None:
        """key 要盯 window 里的 region：没开就开，窗口换了就重开，区域变了就换。"""
        with self._lock:
            w = self._watches.get(key)
            same = w is not None and getattr(w.window, "handle", None) == getattr(window, "handle", None) \
                and w.frames is not None
            if same:
                w.region, w.window = region, window
                return
        self.stop(key)
        w = _Watch(window, region, float(getattr(window, "scale", 1.0) or 1.0))
        w.frames = self.open_frames(window, lambda bgr, t, w=w, key=key: self._frame(key, w, bgr, t))
        with self._lock:
            self._watches[key] = w

    def _frame(self, key: str, w: _Watch, bgr: np.ndarray, t: float) -> None:
        boxes = w.pixels.feed(bgr, t=t)
        if not boxes or w.dirty:
            return
        s = w.scale
        if any(w.region is None or overlaps((x / s, y / s, bw / s, bh / s), w.region) for x, y, bw, bh in boxes):
            w.dirty = True
            self.wake.set()

    def state(self, key: str) -> bool | None:
        """上次 settle 以后关心的那块变过没有；没在盯（开不起来）是 None。"""
        with self._lock:
            w = self._watches.get(key)
        if w is None or w.frames is None:
            return None
        return w.dirty

    def settle(self, key: str) -> None:
        """读完了：从现在起再变才算。"""
        with self._lock:
            w = self._watches.get(key)
        if w is not None:
            w.dirty = False

    def stop(self, key: str) -> None:
        with self._lock:
            w = self._watches.pop(key, None)
        if w is not None and w.frames is not None:
            try:
                w.frames.stop()
            except Exception:  # noqa: BLE001, S110 —— 关不掉的流随进程走
                pass

    def keep_only(self, keys: set[str]) -> None:
        """监控删了、暂停了：那一路画面关掉。"""
        with self._lock:
            gone = [k for k in self._watches if k not in keys]
        for k in gone:
            self.stop(k)

    def close(self) -> None:
        self.keep_only(set())


class PolledFrames:
    """通用的画面来源：每隔 every 秒截一次窗口自己的画面（被挡住也照样截得到）。哪个平台都能用，推流起不来时也用它。"""

    def __init__(self, capture: Callable[[], np.ndarray], on_frame: OnFrame, every: float = 1.0) -> None:
        self._stop = threading.Event()

        def loop() -> None:
            while not self._stop.wait(every):
                try:
                    on_frame(capture(), time.monotonic())
                except Exception:  # noqa: BLE001, S112 —— 窗口暂时没了：下一轮再截
                    continue

        threading.Thread(target=loop, name="window-poll", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
