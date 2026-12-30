"""描线（stroke）：按住鼠标沿一条路走完再松开，画线、画形状、签名、手势连线、圈选都用它。

坐标用某一块的 0–1000（模型按比例说位置最准），程序换成屏幕坐标、按人手的速度连贯走完。
常用形状由程序展开成点：模型不用报一圈点。画完前后两帧一比，看笔走过的地方出没出墨。
follow（沿线描）：模型只给起点、终点（描一圈再给一个对面的点），程序在截图里沿着线找路（automation/vision/line_follow）。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import pairwise

import numpy as np

SHAPES = ("path", "line", "rect", "ellipse", "polygon", "follow")  # follow：沿画面上的线描，点只是路标
SCALE = 1000.0  # 坐标范围
SPACING = 3.0  # 发事件的点间距（屏幕点）：太稀了程序画出来是折线
SPEED = 450.0  # 一笔走多快（点 / 秒），人手描线的速度
MIN_SECONDS, MAX_SECONDS = 0.25, 8.0
ELLIPSE_POINTS = 72
SMOOTH_PER = 12  # 平滑时每两个点之间插几个
INK_RADIUS = 4  # 路线两边多宽算笔迹（像素，按截图）
INK_DIFF = 30  # 像素差多少算出墨
INKED = 0.35  # 路线上至少这么多地方变了才算画上了
STRAY = 0.06  # 路线以外变了的占整个画面这么多：弹出了别的东西 / 整页变了


class StrokeError(ValueError):
    """参数不对：说清楚要怎么写。"""


Point = tuple[float, float]


def _pair(p) -> Point:
    if not isinstance(p, Sequence) or isinstance(p, str) or len(p) != 2:
        raise StrokeError("points 的每个点写成 [x, y]")
    x, y = float(p[0]), float(p[1])
    return (min(max(x, 0.0), SCALE), min(max(y, 0.0), SCALE))


def _box(box) -> tuple[float, float, float, float]:
    if not isinstance(box, Sequence) or isinstance(box, str) or len(box) != 4:
        raise StrokeError("rect / ellipse 要写 box：[左, 上, 右, 下]")
    x0, y0 = _pair(box[:2])
    x1, y1 = _pair(box[2:])
    if abs(x1 - x0) < 1 or abs(y1 - y0) < 1:
        raise StrokeError("box 的宽和高不能是 0")
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def catmull_rom(points: list[Point], closed: bool = False, per: int = SMOOTH_PER) -> list[Point]:
    """过每个点的平滑曲线（centripetal 以外最常用的 uniform Catmull-Rom）。"""
    if len(points) < 3:
        return list(points)
    pts = points + points[:1] if closed else points
    n = len(pts)
    def at(i):
        if closed:
            return pts[i % (n - 1)]
        return pts[min(max(i, 0), n - 1)]
    out: list[Point] = []
    for i in range(n - 1):
        p0, p1, p2, p3 = at(i - 1), at(i), at(i + 1), at(i + 2)
        for k in range(per):
            t = k / per
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * (2 * p1[j] + (-p0[j] + p2[j]) * t + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t2
                                    + (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t3) for j in (0, 1)))
    out.append(pts[-1])
    return out


def expand(shape: str = "path", points=None, box=None, *, smooth: bool = False, close: bool = False) -> list[Point]:
    """形状 → 一笔经过的点（0–1000）。"""
    shape = shape or "path"
    if shape not in SHAPES:
        raise StrokeError(f"shape 只能是 {' / '.join(SHAPES)}")
    if shape == "rect":
        x0, y0, x1, y1 = _box(box)
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    if shape == "ellipse":
        x0, y0, x1, y1 = _box(box)
        cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
        return [(cx + rx * math.cos(a), cy - ry * math.sin(a))
                for a in (2 * math.pi * i / ELLIPSE_POINTS for i in range(ELLIPSE_POINTS + 1))]
    pts = [_pair(p) for p in points or []]
    if len(pts) < 2:
        raise StrokeError(f"{shape} 至少要两个点（points: [[x, y], …]）")
    if shape == "line":
        pts = pts[:2]
    if shape == "follow":  # 只是路标：一路怎么走由截图里的线定，首尾相接也交给它
        return pts
    closed = close or shape == "polygon"
    if smooth and shape != "line":
        return catmull_rom(pts, closed)
    return pts + pts[:1] if closed and pts[0] != pts[-1] else pts


def place(points: list[Point], area: tuple[float, float, float, float]) -> list[Point]:
    """0–1000 → 屏幕坐标（area = x, y, w, h）。"""
    x, y, w, h = area
    return [(x + px / SCALE * w, y + py / SCALE * h) for px, py in points]


def length(points: list[Point]) -> float:
    return sum(math.dist(a, b) for a, b in pairwise(points))


def resample(points: list[Point], spacing: float = SPACING) -> list[Point]:
    """按固定间距重新取点：每一下挪的距离一样，速度才匀。"""
    if len(points) < 2:
        return list(points)
    out, carry = [points[0]], 0.0
    for a, b in pairwise(points):
        seg = math.dist(a, b)
        d = spacing - carry
        while d <= seg:
            t = d / seg
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            d += spacing
        carry = seg - (d - spacing)
    if out[-1] != points[-1]:
        out.append(points[-1])
    return out


def seconds_for(points: list[Point]) -> float:
    return min(max(length(points) / SPEED, MIN_SECONDS), MAX_SECONDS)


def ink(before: np.ndarray, after: np.ndarray, path_px: list[Point]) -> tuple[float, float]:
    """画完前后两帧一比：笔走过的地方有多少变了（出墨），路线以外变了多少（弹了别的东西）。
    path_px 是截图里的像素坐标。"""
    import cv2

    if before is None or after is None or before.shape != after.shape or len(path_px) < 2:
        return 0.0, 0.0
    changed = cv2.absdiff(before, after)
    changed = (changed.max(axis=2) if changed.ndim == 3 else changed) > INK_DIFF
    h, w = changed.shape
    near = np.zeros_like(changed, dtype=np.uint8)
    pts = np.array([[round(x), round(y)] for x, y in path_px], dtype=np.int32)
    cv2.polylines(near, [pts], False, 1, thickness=INK_RADIUS * 2 + 1)
    near = near.astype(bool)
    samples = [(round(x), round(y)) for x, y in resample(path_px, 6.0)]
    hits = 0
    r = INK_RADIUS
    for x, y in samples:
        if 0 <= x < w and 0 <= y < h and changed[max(0, y - r):y + r + 1, max(0, x - r):x + r + 1].any():
            hits += 1
    covered = hits / max(len(samples), 1)
    stray = float((changed & ~near).sum()) / changed.size
    return covered, stray
