"""给网页听的直播声音（手机上看直播）：订阅声音总线和语音播报，加上正看着的帮手的操作音效，混成一条连续的 PCM 交出来。

一个听的人一个 LiveAudio。安静的时候什么也不给（不占网络），有声音了接着给。格式：48 kHz、int16 交错立体声。
"""
from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np

from cyber_worker.automation.broadcast.audio import RATE, AudioBus, AudioMix
from cyber_worker.automation.broadcast.cursor import FocusSounds

DELAY = 0.15      # 混音比现在晚这么久定稿：各路声音到得有先有后
GAP = 0.15        # 秒：播报是一小段一小段来的，两段之间差这么点还算在念
KEEP = 2.0        # 秒：念过的记这么久
QUIET_TAIL = 0.3  # 秒：声音停了再送这么久静音才停，字和字之间的空当不断开


class LiveAudio:
    def __init__(self, bus: AudioBus, workers: Callable[[], tuple[str, dict[str, list]]], sound: Callable[[], bool],
                 speech: AudioBus | None = None, clock: Callable[[], float] = time.monotonic):
        self.buses, self.clock = [bus, *([speech] if speech else [])], clock
        self._mix = AudioMix(clock(), delay=DELAY)
        self._heard = float("-inf")
        self._speech = speech
        self._said: list[tuple[float, float]] = []  # 语音播报的每一段：从什么时候到什么时候
        self._ops = FocusSounds(workers, sound, self._mix.add)

    def start(self) -> None:
        for bus in self.buses:
            bus.subscribe(self._speak if bus is self._speech else self._mix.add)
        self._ops.start()

    def stop(self) -> None:
        for bus in self.buses:
            bus.unsubscribe(self._speak if bus is self._speech else self._mix.add)
        self._ops.stop()

    def _speak(self, at: float, pcm: np.ndarray) -> None:
        self._mix.add(at, pcm)
        self._said = [*(s for s in self._said if s[1] > at - KEEP), (at, at + len(pcm) / RATE)]

    @property
    def speaking(self) -> bool:
        """刚交出去的那一段里有没有人在念：手机上的声波跟着它动（两小段之间的缝不算停）。"""
        at = self.clock() - DELAY
        return any(begin <= at < end + GAP for begin, end in self._said)

    def take(self) -> bytes:
        """上次到现在新定稿的一段；一直安静就是空的。"""
        now = self.clock()
        pcm = self._mix.take(now)
        if np.any(pcm):
            self._heard = now
        return pcm.tobytes() if now - self._heard < QUIET_TAIL else b""
