"""代聊的人发来的图：让模型看一眼说的是什么。同一张图（刷新、翻页后又截到的）只问一次。

又截到时框会差几个像素：在旧图里滑动找新图的中间部分（归一化互相关），几乎一模一样才算同一张。
不用感知哈希：表情包常是同一个身子换张脸，哈希分不开。
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable

import cv2
import numpy as np

from cyber_worker.engine import picture_note

SAME = 0.985  # 相似度到这么高才是同一张
SIZE = 0.15   # 宽、高差出这个比例就不是同一张
RIM = 0.1     # 四边各去掉这么多再比：框会差几个像素
KEEP = 100


def _gray(image: bytes) -> np.ndarray | None:
    return cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_GRAYSCALE) if image else None


def same(a: np.ndarray, b: np.ndarray) -> bool:
    (h, w), (bh, bw) = a.shape, b.shape
    if abs(h - bh) > SIZE * h or abs(w - bw) > SIZE * w:
        return False
    y, x = int(bh * RIM), int(bw * RIM)
    inner = b[y:bh - y, x:bw - x]
    if min(inner.shape) < 8 or inner.shape[0] > h or inner.shape[1] > w:
        return False
    return float(cv2.matchTemplate(a, inner, cv2.TM_CCOEFF_NORMED).max()) >= SAME


class PictureEyes:
    def __init__(self, llm: Callable) -> None:
        self._llm = llm
        self._known: deque[tuple[np.ndarray, str]] = deque(maxlen=KEEP)

    def known(self, image: bytes) -> str:
        """看过的是什么；没看过返回空，不去问。"""
        now = _gray(image)
        return "" if now is None else next((text for old, text in reversed(self._known) if same(old, now)), "")

    def look(self, image: bytes) -> str:
        if got := self.known(image):
            return got
        llm, now = self._llm(), _gray(image)
        text = picture_note.describe(llm, image) if llm is not None and now is not None else ""
        if text and now is not None:
            self._known.append((now, text))
        return text
