"""有没有人在说话（voice activity detection，Silero）：每 32 毫秒的声音给一个 0–1 的可能性。对话时一直听着用。

用语音识别组件里带的那份模型；整段转文字时的切句在 sense_voice.py，用的是 sherpa-onnx 自己的那套。"""
from __future__ import annotations

from pathlib import Path

import numpy as np

RATE = 16_000
FRAME = 512  # 一次看多少个采样


class SpeechMeter:
    def __init__(self, model: Path) -> None:
        import onnxruntime as ort
        ort.disable_telemetry_events()
        how = ort.SessionOptions()
        how.intra_op_num_threads = how.inter_op_num_threads = 1
        self._session = ort.InferenceSession(str(model), how, providers=["CPUExecutionProvider"])
        self._h = self._c = np.zeros((2, 1, 64), np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        prob, self._h, self._c = self._session.run(None, {"x": frame.astype(np.float32)[None], "h": self._h, "c": self._c})
        return float(prob.reshape(-1)[0])
