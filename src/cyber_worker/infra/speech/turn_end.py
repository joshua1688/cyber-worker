"""听语气判断一句话说完没有（end-of-turn detection）：停顿时拿这句的声音问一次，约 30 毫秒。

模型看的是最后 8 秒的对数梅尔频谱（log-mel）。用语音识别组件里带的那份。"""
from __future__ import annotations

from functools import cache
from pathlib import Path

import numpy as np

RATE = 16_000
WINDOW = 8 * RATE
FFT, HOP, MELS = 400, 160, 80


@cache
def _filters() -> np.ndarray:
    """梅尔滤波器组（Slaney 刻度、按面积归一）：(频点, MELS)。"""
    step = np.log(6.4) / 27
    top = 15 + np.log(RATE / 2 / 1000) / step  # 1000 赫兹以下是直线，以上按对数
    mel = np.linspace(0, top, MELS + 2)
    edge = np.where(mel < 15, mel * 200 / 3, 1000 * np.exp(step * (mel - 15)))
    gap, away = np.diff(edge), edge[None] - np.linspace(0, RATE / 2, FFT // 2 + 1)[:, None]
    shape = np.maximum(0, np.minimum(-away[:, :-2] / gap[:-1], away[:, 2:] / gap[1:]))
    return shape * (2 / (edge[2:] - edge[:-2]))


def log_mel(voice: np.ndarray) -> np.ndarray:
    """最后 8 秒的频谱，不够的在前面补静音：(MELS, 800)。"""
    x = voice[-WINDOW:].astype(np.float32)
    x = np.pad(x, (WINDOW - len(x), 0))
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    x = np.pad(x.astype(np.float64), FFT // 2, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(x, FFT)[::HOP][:WINDOW // HOP]
    power = np.abs(np.fft.rfft(frames * np.hanning(FFT + 1)[:-1])) ** 2
    out = np.log10(np.maximum(1e-10, power @ _filters())).T
    return ((np.maximum(out, out.max() - 8) + 4) / 4).astype(np.float32)


class TurnEnd:
    def __init__(self, model: Path) -> None:
        import onnxruntime as ort
        ort.disable_telemetry_events()
        how = ort.SessionOptions()
        how.intra_op_num_threads = how.inter_op_num_threads = 1
        self._session = ort.InferenceSession(str(model), how, providers=["CPUExecutionProvider"])

    def __call__(self, voice: np.ndarray) -> float:
        return float(self._session.run(None, {"input_features": log_mel(voice)[None]})[0].reshape(-1)[0])
