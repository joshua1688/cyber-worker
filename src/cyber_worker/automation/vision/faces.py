"""找出图里的人脸（face detection）：YuNet 小模型，随软件带着，直接用 onnxruntime 跑，不靠 OpenCV 的 dnn 模块（打包版没有）。"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import cv2
import numpy as np

MODEL = Path(__file__).parent / "models" / "face_detection_yunet_2023mar.onnx"
SIDE = 640        # 模型吃 640×640
SCORE = 0.7       # 有多大把握才算脸
OVERLAP = 0.3     # 两个框重叠这么多算同一张脸
STRIDES = (8, 16, 32)
_lock = threading.Lock()


@dataclass(frozen=True)
class Face:
    x: float
    y: float
    w: float
    h: float
    score: float


@cache
def _session():
    import onnxruntime as ort
    ort.disable_telemetry_events()  # 不往外传使用统计
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    return ort.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])


def find(img: np.ndarray) -> list[Face]:
    """BGR 图里的脸，把握大的在前，坐标是原图像素。"""
    h, w = img.shape[:2]
    k = SIDE / max(h, w)
    small = cv2.resize(img, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((SIDE, SIDE, 3), np.uint8)
    canvas[:small.shape[0], :small.shape[1]] = small
    with _lock:
        session = _session()
        names = [o.name for o in session.get_outputs()]
        out = dict(zip(names, session.run(None, {"input": canvas.transpose(2, 0, 1)[None].astype(np.float32)}), strict=True))
    rows: list[Face] = []
    for s in STRIDES:
        n = SIDE // s
        score = np.sqrt(np.clip(out[f"cls_{s}"][0, :, 0], 0, 1) * np.clip(out[f"obj_{s}"][0, :, 0], 0, 1))
        for i in np.flatnonzero(score >= SCORE):
            dx, dy, dw, dh = out[f"bbox_{s}"][0, i]
            bw, bh = float(np.exp(dw)) * s, float(np.exp(dh)) * s
            cx, cy = (i % n + float(dx)) * s, (i // n + float(dy)) * s
            rows.append(Face((cx - bw / 2) / k, (cy - bh / 2) / k, bw / k, bh / k, float(score[i])))
    rows.sort(key=lambda f: -f.score)
    kept: list[Face] = []
    for f in rows:
        if all(_iou(f, g) < OVERLAP for g in kept):
            kept.append(f)
    return kept


def _iou(a: Face, b: Face) -> float:
    w = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    h = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    both = max(0.0, w) * max(0.0, h)
    return both / (a.w * a.h + b.w * b.h - both or 1.0)
