"""把窗口截图按分栏线切成几栏：会话列表、聊天、成员名单。只看线，不看字。"""

from __future__ import annotations

import cv2
import numpy as np

SEPARATOR = 0.8  # 一条竖线在这么多行上都是明显的边（面板边框、底色交界）：算分栏线。
# 面板边框从上贯穿到下（QQ 实测 85%–94%）；占满大半个区域的长气泡，它的左边也有七成（不能把头像和消息切开）
LINE_BREAK = 6  # 分栏线中间断开不到这么多点的算连着（被图标、圆角盖住一小截）
MIN_COLUMN = 40  # 分出来的一栏至少这么宽（点），太窄的是滚动条、细边框，不算一栏
SAME_GROUND = 5  # 两块底色差不到这么多色阶：同一块底


def _unbroken(g: np.ndarray, x: int, scale: float) -> bool:
    """x 和 x+1 两列之间的边是不是一条连着的线。对齐的几张图、几个气泡的边连起来也能占满大半行，可它在两条消息之间会断开；
    两侧底色不一样的是两块面板的交界，断了也算（选中的那一行和旁边一个颜色）。"""
    on = np.flatnonzero(np.abs(g[:, x + 1] - g[:, x]) > 8)
    stops = np.flatnonzero(np.diff(on) > LINE_BREAK * scale)
    starts, ends = np.r_[on[0], on[stops + 1]], np.r_[on[stops], on[-1]]
    if (ends - starts + 1).max() >= SEPARATOR * len(g):
        return True

    def ground(part: np.ndarray) -> int:
        return int(np.bincount(part.ravel()).argmax()) if part.size else -1

    return abs(ground(g[:, :x]) - ground(g[:, x + 2:])) > SAME_GROUND


def separators(crop: np.ndarray, scale: float) -> list[int]:
    """分栏线的 x（像素）：这一列和左边一列在大半行上都差得明显（面板边框、两块底色的交界）。
    气泡、头像的边只占几行，不算。挨着的几列算一条。"""
    if crop.shape[1] < 3:
        return []
    g = (cv2.cvtColor(crop[:, :, :3], cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop).astype(np.int16)
    edge = (np.abs(np.diff(g, axis=1)) > 8).mean(axis=0)  # 每条竖线上有明显的边的行占多少
    xs = [int(x) + 1 for x in np.flatnonzero(edge >= SEPARATOR) if _unbroken(g, int(x), scale)]
    out: list[int] = []
    for x in xs:
        if out and x - out[-1] <= 3 * scale:
            continue
        out.append(x)
    edges, wide = [0, *out, crop.shape[1]], MIN_COLUMN * scale
    return [x for x, a, b in zip(out, edges, edges[2:], strict=False) if x - a >= wide and b - x >= wide]
