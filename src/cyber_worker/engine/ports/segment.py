"""认整体（promptable segmentation）：
- 给一张图和一个框，抠出框里那一个东西完整的轮廓（segment）。哪一个由调用方先定（大模型找框、好几个时标号挑），
  这里只负责把轮廓抠准：大模型给的框边界不准，只露出一点的部分（叶子、车尾）要靠轮廓。
- 给一个英文名词短语，找出图里每一个这样的东西（find_all）：数东西用，不靠大模型数。
实现：infra/vision/sam.py（SAM 3，后台进程里跑）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np


class SegmentUnavailable(RuntimeError):
    """认整体用不了（模型没下、进程起不来）：调用方退回不用它的做法。"""


@dataclass(frozen=True)
class Whole:
    mask: np.ndarray    # 和原图一样大的 bool 数组：这个东西占的每个像素
    score: float        # 模型对这块轮廓的把握 0–1


class Segmenter(Protocol):
    def segment(self, image: np.ndarray, box: tuple[float, float, float, float]) -> Whole | None:
        """image：RGB 数组；box：（左, 上, 右, 下）像素。抠不出来是 None。"""

    def find_all(self, image: np.ndarray, phrase: str) -> list[Whole]:
        """image：RGB 数组；phrase：英文名词短语（apple、red car）。每一个一块，按把握从高到低。"""
