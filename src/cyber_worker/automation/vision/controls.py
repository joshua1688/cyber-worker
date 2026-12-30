"""在截图上找能点的东西（UI element detection）：程序读不到控件时（游戏、画布、只有画面的窗口）靠它。

我们自己练的单类检测模型（CenterNet 式：ResNet-18 → 1/4 分辨率的「控件中心」热图 + 宽高），导出成 ONNX，
用 onnxruntime 在 CPU 上跑。模型文件放在 user_data/models/controls/det.onnx；没有这个文件就不找（功能照常，只是看不到）。
"""
from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

STRIDE = 4          # 热图一格 = 原图 4 像素
THRESH = 0.33       # 中心热度到这么高才算一个控件（调参那一半上找到率和多找的平衡点）
# 按框的大小（长边，点）各用各的门槛：中等按钮放宽一点，大的收紧一点（调参那一半上挑的，考试那一半验过：多找回 9 个）
SIZE_EDGES = (24, 56, 120)
SIZE_THRESH = (0.33, 0.30, 0.33, 0.36)
FLOOR = min(SIZE_THRESH)
# 大图、大卡片在原图上常常只露出一部分特征：再缩小一半找一遍，只补够大的（多一遍只多四分之一的计算）
HALF = 0.5
BIG_SIDE = 56       # 缩小那一遍只要长边至少这么多点的
BIG_THRESH = 0.4
TOP = 300           # 一张图最多给这么多个
MAX_SIDE = 2048     # 太大的图先缩小（速度）；框再按比例放回去
_MEAN = np.array([0.485, 0.456, 0.406], np.float32).reshape(3, 1, 1)
_STD = np.array([0.229, 0.224, 0.225], np.float32).reshape(3, 1, 1)


class ControlDetector:
    def __init__(self, model: Path) -> None:
        self.model = model
        self._session = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self.model.is_file()

    def _load(self):
        if self._session is None:
            import onnxruntime as ort
            ort.disable_telemetry_events()  # 不往外传使用统计
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            self._session = ort.InferenceSession(str(self.model), opts, providers=["CPUExecutionProvider"])
        return self._session

    def _pass(self, bgr: np.ndarray, k: float, floor: float) -> list[tuple[float, float, float, float, float]]:
        """缩放 k 倍跑一遍模型：[(x, y, w, h, 分数)]，换回原图像素，分数高的在前。"""
        h0, w0 = bgr.shape[:2]
        img = cv2.resize(bgr, (round(w0 * k), round(h0 * k)), interpolation=cv2.INTER_AREA) if k < 1 else bgr
        h, w = img.shape[:2]
        ph, pw = (32 - h % 32) % 32, (32 - w % 32) % 32
        pad = cv2.copyMakeBorder(np.ascontiguousarray(img[:, :, :3]), 0, ph, 0, pw, cv2.BORDER_REPLICATE)
        x = (pad[:, :, ::-1].astype(np.float32).transpose(2, 0, 1) / 255.0 - _MEAN) / _STD
        with self._lock:
            heat, size = self._load().run(None, {"image": x[None]})
        heat = 1 / (1 + np.exp(-heat[0, 0]))
        peak = (heat == cv2.dilate(heat, np.ones((3, 3), np.uint8))) & (heat > floor)  # 一个控件只留一个最高点
        ys, xs = np.nonzero(peak)
        order = np.argsort(-heat[ys, xs])[:TOP]
        out = []
        for i in order:
            y, xx = int(ys[i]), int(xs[i])
            bw, bh = float(np.exp(size[0, 0, y, xx])), float(np.exp(size[0, 1, y, xx]))
            cx, cy = (xx + 0.5) * STRIDE, (y + 0.5) * STRIDE
            if cx < w and cy < h:
                out.append(((cx - bw / 2) / k, (cy - bh / 2) / k, bw / k, bh / k, float(heat[y, xx])))
        return out

    def detect(self, bgr: np.ndarray, thresh: float | None = None,
               scale: float = 1.0) -> list[tuple[float, float, float, float, float]]:
        """截图（BGR）里能点的东西：[(x, y, w, h, 分数)]，原图像素，分数高的在前。
        scale = 截图像素 / 点（门槛按点算的大小分档）；thresh 给了就所有大小都用它、不补大框。"""
        h0, w0 = bgr.shape[:2]
        k = min(1.0, MAX_SIDE / max(h0, w0))
        s = scale or 1.0
        if thresh is not None:
            return [b for b in self._pass(bgr, k, thresh) if b[4] > thresh]
        out = [b for b in self._pass(bgr, k, FLOOR) if b[4] >= size_thresh(max(b[2], b[3]) / s)]
        for b in self._pass(bgr, k * HALF, BIG_THRESH):
            if max(b[2], b[3]) / s >= BIG_SIDE and not any(_centre_in(g, b) for g in out):
                out.append(b)
        return sorted(out, key=lambda b: -b[4])


def size_thresh(side: float) -> float:
    """长边 side 点的框用哪个门槛。"""
    return SIZE_THRESH[sum(side >= e for e in SIZE_EDGES)]


def _centre_in(a, b) -> bool:
    """a 的中心落在 b 里（缩小那一遍补的大框里已经有原来那一遍的框：不重复）。"""
    cx, cy = a[0] + a[2] / 2, a[1] + a[3] / 2
    return b[0] <= cx <= b[0] + b[2] and b[1] <= cy <= b[1] + b[3]
