"""给网页听的直播声音（手机上看直播）：订阅声音总线和语音播报，加上正看着的帮手的操作音效，混成一条连续的 PCM 交出来。

一个听的人一个 LiveAudio。安静的时候什么也不给（不占网络），有声音了接着给。格式：48 kHz、int16 交错立体声。
"""
from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np

from cyber_worker.automation.broadcast.audio import AudioBus, AudioMix
from cyber_worker.automation.broadcast.cursor import FocusSounds

DELAY = 0.15      # 混音比现在晚这么久定稿：各路声音到得有先有后
QUIET_TAIL = 0.3  # 秒：声音停了再送这么久静音才停，字和字之间的空当不断开


class LiveAudio:
    def __init__(self, bus: AudioBus, workers: Callable[[], tuple[str, dict[str, list]]], sound: Callable[[], bool],
                 speech: AudioBus | None = None, clock: Callable[[], float] = time.monotonic):
        self.buses, self.clock = [bus, *([speech] if speech else [])], clock
        self._mix = AudioMix(clock(), delay=DELAY)
        self._heard = float("-inf")
        self._ops = FocusSounds(workers, sound, self._mix.add)

    def start(self) -> None:
        for bus in self.buses:
            bus.subscribe(self._mix.add)
        self._ops.start()

    def stop(self) -> None:
        for bus in self.buses:
            bus.unsubscribe(self._mix.add)
        self._ops.stop()

    def take(self) -> bytes:
        """上次到现在新定稿的一段；一直安静就是空的。"""
        now = self.clock()
        pcm = self._mix.take(now)
        if np.any(pcm):
            self._heard = now
        return pcm.tobytes() if now - self._heard < QUIET_TAIL else b""
