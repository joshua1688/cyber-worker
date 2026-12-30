"""一排等距的格子（日期栏、标签页、筛选项）里哪个是选中的：应用自己画的常常不把「选中」报给系统，截图认的更没有。
看底色认：等距排开的几列里只有一列的底色和别的都不一样，那一列就是选中的。"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

Rect = tuple[float, float, float, float]  # 左、上、宽、高

COLUMNS = 4       # 一排至少这么多列才比：两三个按钮并排时，颜色不一样的多半是主按钮，不是选中
PITCH = 0.2       # 相邻两列中心的距离差在这么多以内算等距：列表里一行的时间、标签、价格不等距，不比
DIFF = 40.0       # 底色差这么多（RGB 距离）算不一样
ALIKE = 15.0      # 别的几列互相之间最多差这么多：一排图片颜色各不相同，不比


def _ground(shot: np.ndarray, rect: Rect, origin: tuple[float, float], k: float) -> np.ndarray | None:
    """框里面的底色：中位数（字占的地方少，不影响）。"""
    x0, y0 = int((rect[0] - origin[0]) * k), int((rect[1] - origin[1]) * k)
    x1, y1 = int(x0 + rect[2] * k), int(y0 + rect[3] * k)
    patch = shot[max(0, y0):max(0, y1), max(0, x0):max(0, x1), :3]
    return np.median(patch.reshape(-1, 3), axis=0).astype(float) if patch.size >= 27 else None


def _columns(row: list[int], rects: Sequence[Rect]) -> list[list[int]]:
    """一排里的各项按左右归成列（格子里上下两行字是同一列），从左到右。"""
    out: list[list[int]] = []
    right = float("-inf")
    for j in sorted(row, key=lambda j: rects[j][0]):
        x, w = rects[j][0], rects[j][2]
        if out and x < right:
            out[-1].append(j)
        else:
            out.append([j])
        right = max(right, x + w)
    return out


def _even_run(columns: list[list[int]], rects: Sequence[Rect]) -> list[list[int]]:
    """中心等距的最长一段。"""
    mid = [(min(rects[j][0] for j in c) + max(rects[j][0] + rects[j][2] for j in c)) / 2 for c in columns]
    best: list[list[int]] = []
    for a in range(len(columns) - 1):
        gap, b = mid[a + 1] - mid[a], a + 1
        while b + 1 < len(columns) and abs(mid[b + 1] - mid[b] - gap) <= PITCH * gap:
            b += 1
        if b - a + 1 > len(best):
            best = columns[a:b + 1]
    return best


def highlighted(rects: Sequence[Rect], shot: np.ndarray, origin: tuple[float, float], k: float) -> set[int]:
    """选中的那一列里的各项（第几个）。k：每点多少像素。"""
    out: set[int] = set()
    grounds = [_ground(shot, r, origin, k) for r in rects]
    for seed in rects:
        row = [j for j, b in enumerate(rects) if grounds[j] is not None and b[3] <= seed[3]
               and seed[1] <= b[1] + b[3] / 2 <= seed[1] + seed[3]]
        run = _even_run(_columns(row, rects), rects)
        if len(run) < COLUMNS:
            continue
        tone = np.array([np.median([grounds[j] for j in c], axis=0) for c in run])
        off = np.linalg.norm(tone - np.median(tone, axis=0), axis=1)
        odd = np.flatnonzero(off > DIFF)
        if len(odd) == 1 and np.all(np.delete(off, odd[0]) <= ALIKE):
            out.update(run[odd[0]])
    return out
