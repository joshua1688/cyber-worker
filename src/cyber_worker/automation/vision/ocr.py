"""文字识别（OCR）：RapidOCR（PaddleOCR 的 PP-OCRv6 模型，onnxruntime 跑；模型打包在安装包里，不用另外下载）。

屏幕上的字都是横平竖直的：不做方向分类，每段字取外接矩形。
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

MIN_SCORE = 0.5  # 识别置信度低于这个的当没认出来
CACHE = 4  # 记住最近几张图的结果：执行时附近一小块、整个窗口交替着认
# 比这高的图（长截图）切成一段段认：整张送进去会先缩小，字就糊了；上下重叠一截，切口处的字总有一段是完整的
TILE, OVERLAP = 1200, 160


class OcrUnavailable(RuntimeError):
    """文字识别用不了（没装好）。消息里写了怎么办。"""


@dataclass(frozen=True)
class TextBox:
    text: str
    x: float  # 在图里的位置（像素，左上角）
    y: float
    w: float
    h: float
    score: float  # 识别置信度 0–1

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2


def _rapidocr():
    import onnxruntime as ort
    from rapidocr import RapidOCR

    ort.disable_telemetry_events()  # 不往外传使用统计
    return RapidOCR(params={"Global.use_cls": False, "Global.text_score": MIN_SCORE, "Global.log_level": "error"})


def _bgr(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return np.repeat(img[:, :, None], 3, axis=2)
    return img[:, :, :3] if img.shape[2] == 4 else img


class Ocr:
    """认出图里所有的字。引擎第一次用时加载（一两秒），之后常驻；同一时刻只认一张图。"""

    def __init__(self, engine: Callable[[], object] = _rapidocr) -> None:
        self._make = engine
        self._engine = None
        self._lock = threading.Lock()
        self._cache: dict[bytes, list[TextBox]] = {}  # 最近几张图的指纹 → 结果

    @property
    def ready(self) -> bool:
        """引擎已经加载好：认字不用再等。"""
        return self._engine is not None

    def load(self) -> None:
        """加载引擎。执行时在开始找字之前调，不占「最多等几秒」。"""
        with self._lock:
            if self._engine is not None:
                return
            try:
                self._engine = self._make()
            except Exception as e:  # 装得不全时报什么的都有，统一成一句能照着做的话
                raise OcrUnavailable(f"文字识别没装好（{type(e).__name__}）：在项目目录运行 uv sync，再重启 studio") from e

    def read_line(self, img: np.ndarray) -> str:
        """只认一行字（不先找字在哪）：头像旁边名字那一小块，整窗认的时候常常漏掉（深色底上的「∞」），单独认得出。"""
        self.load()
        with self._lock:
            res = self._engine(np.ascontiguousarray(_bgr(img)), use_det=False, use_cls=False, use_rec=True)
        texts = [t for t, sc in zip(res.txts or (), res.scores or (), strict=False) if sc >= MIN_SCORE and t.strip()]
        return texts[0].strip() if texts else ""

    def read(self, img: np.ndarray) -> list[TextBox]:
        """图里所有认得出的字（一行一个框），从上到下、从左到右。"""
        self.load()
        img = np.ascontiguousarray(_bgr(img))
        # 等字出现时画面常常一动不动：和最近认过的一模一样就不再认一遍（认一个窗口要几百毫秒，算指纹不到 1 毫秒）
        key = hashlib.blake2b(img.data, digest_size=16, person=str(img.shape).encode()[:16]).digest()
        with self._lock:
            if key in self._cache:
                return list(self._cache[key])
            h = img.shape[0]
            out = []
            starts = list(range(0, max(1, h - OVERLAP), TILE - OVERLAP)) if h > TILE else [0]
            for k, top in enumerate(starts):
                bottom = min(h, top + TILE) if h > TILE else h
                # 每段只要中心落在自己这一截里的字：重叠处的字归上面那段还是下面那段，只算一次
                lo = 0 if k == 0 else top + OVERLAP / 2
                hi = h if k == len(starts) - 1 else bottom - OVERLAP / 2
                res = self._engine(np.ascontiguousarray(img[top:bottom]), use_det=True, use_cls=False, use_rec=True)
                for quad, text, score in zip(res.boxes if res.boxes is not None else [], res.txts or (), res.scores or ()):
                    (x0, y0), (x1, y1) = np.asarray(quad).min(axis=0), np.asarray(quad).max(axis=0)
                    cy = top + (y0 + y1) / 2
                    if score >= MIN_SCORE and text.strip() and lo <= cy < hi:
                        out.append(TextBox(text, float(x0), float(top + y0), float(x1 - x0), float(y1 - y0), float(score)))
            out.sort(key=lambda b: (b.y, b.x))
            self._cache[key] = out
            while len(self._cache) > CACHE:
                del self._cache[next(iter(self._cache))]
        return list(out)
