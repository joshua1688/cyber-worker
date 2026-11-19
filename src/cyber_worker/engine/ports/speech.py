"""语音识别接口（speech-to-text）：给一段音频，拿回带时间的一句句文字。不关心用的是哪个模型。

实现：infra/speech/sense_voice.py（SenseVoice-Small + Silero VAD，本机 onnxruntime 跑）。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class Segment:
    start: float      # 秒
    end: float        # 秒
    text: str


class SpeechUnavailable(RuntimeError):
    """识别模型用不了（没装、下载不下来）：说清楚原因，不当成「视频里没人说话」。"""


class SpeechToText(Protocol):
    sample_rate: int

    def transcribe(self, samples: np.ndarray, progress: Callable[[float], None] | None = None) -> list[Segment]:
        """samples：单声道 float32（-1..1），采样率 sample_rate。返回按时间排好的一句句文字（没人说话就是空）。
        progress：做到几成（0–1），隔一会儿报一次。"""
        ...
