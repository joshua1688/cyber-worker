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
    text: str         # 人说的话（台词）
    speaker: int = 0  # 第几个声音（按音色分，从 1 数，按第一次出现排）；0 = 没分（模型没下、只有一个人）
    lang: str = ""    # 语种（中文 / 英文 / 粤语 / 日语 / 韩语）
    sure: bool = True # 听音色归到这个人拿得准；拿不准的（太短、和别人也像）可以再按台词核对
    pitch: float = 0.0  # 这句话的音高（基频 Hz，有声部分的中位数）；0 = 没量（没分说话人、量不出来）


class SpeechUnavailable(RuntimeError):
    """识别模型用不了（没装、下载不下来）：说清楚原因，不当成「视频里没人说话」。"""


class SpeechToText(Protocol):
    sample_rate: int

    def transcribe(self, samples: np.ndarray, progress: Callable[[float], None] | None = None) -> list[Segment]:
        """samples：单声道 float32（-1..1），采样率 sample_rate。返回按时间排好的一句句文字（没人说话就是空）。
        progress：做到几成（0–1），隔一会儿报一次。"""
        ...
