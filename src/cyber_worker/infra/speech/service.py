"""语音识别服务：全程序共用一份（助手听语音消息、以后监控、游戏……），模型用到时才加载，闲一阵就卸掉。

给任意采样率的单声道声音，先重采样到模型要的 16 kHz，再交给 SenseVoice。几处同时要：一个一个来（共用一份模型）。
模型没下载时 available() 是 False，transcribe 抛 SpeechUnavailable（说清楚，不当成「没人说话」）。
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import numpy as np

from cyber_worker.engine.ports.speech import Segment, SpeechUnavailable

IDLE = 300.0   # 这么久没人用就卸掉模型（占两三百兆内存）
KEY = "speech"


def resample(samples: np.ndarray, rate: int, to: int) -> np.ndarray:
    """线性插值重采样（说话识别够用）。"""
    x = np.asarray(samples, np.float32)
    if rate == to or not x.size:
        return x
    n = max(1, round(len(x) * to / rate))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


class SpeechService:
    def __init__(self, models_root: Path, threads: int = 4):
        self.root = Path(models_root)
        self.threads = threads
        self._lock = threading.Lock()
        self._model: Any = None
        self._timer: threading.Timer | None = None

    def available(self) -> bool:
        from cyber_worker.infra import models
        return models.ready(self.root, KEY)

    def transcribe(self, samples: np.ndarray, rate: int) -> list[Segment]:
        """一句句说的话（按时间）；没人说话是空的。"""
        if not self.available():
            raise SpeechUnavailable("语音识别模型还没下载")
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            if self._model is None:
                from cyber_worker.infra.speech.sense_voice import SenseVoice
                self._model = SenseVoice(self.root / KEY, threads=self.threads)
            model = self._model
            try:
                return [s for s in model.transcribe(resample(samples, rate, model.sample_rate)) if s.text]
            finally:
                self._timer = threading.Timer(IDLE, self._unload)
                self._timer.daemon = True
                self._timer.start()

    def _unload(self) -> None:
        with self._lock:
            self._model = None
