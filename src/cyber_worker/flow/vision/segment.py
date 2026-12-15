"""一个东西的轮廓（bool 数组）上量出来的：落在哪几格（只露出一点也算）、外框、按得住的点。"""
from __future__ import annotations

import numpy as np

Box = tuple[int, int, int, int]

CELL_SHARE = 0.003  # 一格里它占到这么多就算有（实测 40 题：0.001–0.003 一样准，0.005 开始漏边上的格子）


def cell_shares(mask: np.ndarray, cells: list[Box]) -> list[float]:
    """每格里它占了这格的多少（0–1）。"""
    out = []
    for x0, y0, x1, y1 in cells:
        part = mask[max(0, y0):y1, max(0, x0):x1]
        out.append(float(part.mean()) if part.size else 0.0)
    return out


def cells_of(mask: np.ndarray, cells: list[Box]) -> list[int]:
    """含有它的格子编号（从 1 开始，从小到大）。"""
    return [i for i, s in enumerate(cell_shares(mask, cells), 1) if s >= CELL_SHARE]


def bounds(mask: np.ndarray) -> tuple[float, float, float, float] | None:
    """轮廓的外框（左, 上, 右, 下，像素；右、下是开区间）；空的是 None。"""
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return None
    return float(xs.min()), float(ys.min()), float(xs.max() + 1), float(ys.max() + 1)


def inner_point(mask: np.ndarray) -> tuple[float, float] | None:
    """轮廓里离边最远的一点（距离变换的最大处）：点、按住它最稳。空的是 None。"""
    import cv2
    if not mask.any():
        return None
    dist = cv2.distanceTransform(np.pad(mask, 1).astype(np.uint8), cv2.DIST_L2, 5)[1:-1, 1:-1]
    y, x = np.unravel_index(int(dist.argmax()), dist.shape)
    return float(x), float(y)
