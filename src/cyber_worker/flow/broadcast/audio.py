"""广播用的声音：声音总线（fan-out）把各个声源（游戏声音、助手的操作音效）发给订阅者（录像、推流）；
时间线混音（timeline mixing）把多路带时间戳的 PCM 混到一条连续的声音轨上。只依赖 numpy，父进程和编码子进程都能用。

PCM 统一为 48 kHz、int16 交错立体声 (采样数, 2)；时间戳是 time.monotonic()（各进程同一个时钟）。
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import suppress

import numpy as np

RATE = 48_000
DELAY = 0.25      # 混音比画面晚这么久才定稿：这段时间内晚到的声音块仍能混进去（jitter buffer）
MAX_AHEAD = 5.0   # 时间戳比当前时间线超前这么多的声音块丢掉（时钟跳变）

Listener = Callable[[float, np.ndarray], None]


class AudioBus:
    """声音总线：push(at, pcm) 发给所有订阅者；订阅者出错不影响别的订阅者和声源。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._subs: list[Listener] = []

    def subscribe(self, fn: Listener) -> None:
        with self._lock:
            if fn not in self._subs:
                self._subs.append(fn)

    def unsubscribe(self, fn: Listener) -> None:
        with self._lock:
            if fn in self._subs:
                self._subs.remove(fn)

    @property
    def active(self) -> bool:
        """有没有订阅者：没有就不必去抓声音。"""
        return bool(self._subs)

    def push(self, at: float, pcm: np.ndarray) -> None:
        with self._lock:
            subs = list(self._subs)
        for fn in subs:
            with suppress(Exception):  # 一个订阅者坏了不影响别的
                fn(at, pcm)


def resample(mono: np.ndarray, src_rate: int) -> np.ndarray:
    """单声道浮点（-1..1）→ RATE 的 int16 立体声（线性插值）。"""
    mono = np.asarray(mono, np.float32)
    if src_rate != RATE and len(mono):
        n = max(1, round(len(mono) * RATE / src_rate))
        mono = np.interp(np.linspace(0, len(mono) - 1, n), np.arange(len(mono)), mono).astype(np.float32)
    x = (np.clip(mono, -1, 1) * 32767).astype(np.int16)
    return np.stack([x, x], 1)


class AudioMix:
    """时间线混音：t0 对应第 0 个采样。add 把一段声音按时间戳叠加上去（重叠的相加），take 交出已经定稿的部分
    （没有声音的地方是静音）。比已交出部分还早的声音丢掉。"""

    def __init__(self, t0: float, delay: float = DELAY):
        self.t0, self.delay = t0, delay
        self.written = 0                                  # 已交出的采样数
        self._buf = np.zeros((0, 2), np.float32)          # 从 written 开始、还没交出的混音
        self._lock = threading.Lock()

    def add(self, at: float, pcm: np.ndarray) -> None:
        if not len(pcm):
            return
        start = round((at - self.t0) * RATE)
        x = np.asarray(pcm, np.float32).reshape(-1, 2)
        with self._lock:
            if start < self.written:                      # 前面一截已经交出去了：只要后面的
                x, start = x[self.written - start:], self.written
            if not len(x) or start - self.written > (MAX_AHEAD + self.delay) * RATE + len(self._buf):
                return
            end = start - self.written + len(x)
            if end > len(self._buf):
                self._buf = np.concatenate([self._buf, np.zeros((end - len(self._buf), 2), np.float32)])
            self._buf[start - self.written:end] += x

    def take_until(self, samples: int) -> np.ndarray:
        """交出到第 samples 个采样为止的混音（int16）。"""
        with self._lock:
            n = samples - self.written
            if n <= 0:
                return np.zeros((0, 2), np.int16)
            out = self._buf[:n]
            if len(out) < n:
                out = np.concatenate([out, np.zeros((n - len(out), 2), np.float32)])
            self._buf = self._buf[n:]
            self.written = samples
        return np.clip(out, -32768, 32767).astype(np.int16)

    def take(self, now: float) -> np.ndarray:
        """交出到 now - delay 为止的混音。"""
        return self.take_until(int((now - self.t0 - self.delay) * RATE))
