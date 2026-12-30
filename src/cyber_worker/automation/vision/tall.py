"""很高的长图分段认：一次认一整张会越长越慢。每段多看一截下面的（一条消息不会被切成两半），只留从这一段里开始的。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import numpy as np

from cyber_worker.automation.vision.read import Block

CHUNK = 6000  # 一段多高（像素）
OVERLAP = 1500  # 往下多看这么高：一条长消息、大图也放得下
LEAD = 120  # 往上多看这么高：正好从段边上开始的头像不被切掉


def read_tall(image: np.ndarray, read: Callable[[np.ndarray], list[Block]]) -> list[Block]:
    height = image.shape[0]
    if height <= CHUNK + OVERLAP:
        return read(image)
    out: list[Block] = []
    for top in range(0, height, CHUNK):
        start = max(0, top - LEAD)
        for b in read(image[start:min(height, top + CHUNK + OVERLAP)]):
            if top <= b.y + start < top + CHUNK:
                out.append(replace(b, y=b.y + start, pics=tuple((x, y + start, w, h) for x, y, w, h in b.pics)))
    return out
