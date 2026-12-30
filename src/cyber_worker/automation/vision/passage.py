"""在画出来的通道里找路（path planning on a free-space map）：迷宫、沿路拖、不能碰边的题都是这一类。

不假设是格子：和底色一样的地方算能走（free space），别的颜色算挡路（墙、边线、装饰）；
起点、终点那两样东西本身不是底色，把框里连着中心的那一整块当能走。
缩小时一块里有一点挡路就整块算挡路（墙再细也不会被缩没）；再按离墙多远加权（distance transform），
找出的最短路贴着通道中间走，不擦墙。坐标都是传进来那张图的像素。
"""
from __future__ import annotations

import heapq
import math

import numpy as np

WORK = 320          # 找路时图缩到长边这么多格
SAME = 40           # 和底色每个通道差这么多以内算底色
EDGE = 2            # 起点、终点那样东西往外多算几像素（描边、抗锯齿的那圈）
CENTER = 6.0        # 离墙越近越贵：代价 1 + CENTER / 离墙距离
SIMPLIFY = 0.6      # 路线化简（approxPolyDP）的容差：工作格

Point = tuple[float, float]
Box = tuple[float, float, float, float]  # x0, y0, x1, y1


def ground(img: np.ndarray) -> np.ndarray:
    """底色：出现最多的颜色（按 8 级量化数）。"""
    q = (img[..., :3] // 32).reshape(-1, 3).astype(np.int32)
    codes = q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2]
    top = int(np.bincount(codes).argmax())
    picked = img[..., :3].reshape(-1, 3)[codes == top]
    return np.median(picked, axis=0)


def free_space(img: np.ndarray, holes: list[Box]) -> np.ndarray:
    """能走的地方（True）：底色，加上起点、终点那两样东西本身（框里连着中心的那一整块不是底色的，连描边一起）。"""
    import cv2
    free = (np.abs(img[..., :3].astype(np.int16) - ground(img).astype(np.int16)).max(axis=2) <= SAME)
    h, w = free.shape
    for x0, y0, x1, y1 in holes:
        a, b = max(0, int(x0)), max(0, int(y0))
        c, d = min(w, math.ceil(x1)), min(h, math.ceil(y1))
        cx, cy = min(c - 1, int((x0 + x1) / 2)) - a, min(d - 1, int((y0 + y1) / 2)) - b
        if c - a < 1 or d - b < 1 or cx < 0 or cy < 0:
            continue
        part = free[b:d, a:c]
        _n, lab = cv2.connectedComponents((~part).astype(np.uint8))
        if part[cy, cx] or not lab[cy, cx]:
            continue
        body = cv2.dilate((lab == lab[cy, cx]).astype(np.uint8), np.ones((EDGE * 2 + 1, EDGE * 2 + 1), np.uint8))
        part |= body.astype(bool)
    return free


def _shrink(free: np.ndarray) -> tuple[np.ndarray, float]:
    """缩到长边 WORK 格：一格里全是能走的才算能走。回 (小图, 缩小倍数)。"""
    import cv2
    h, w = free.shape
    f = max(1.0, max(h, w) / WORK)
    if f == 1.0:
        return free, 1.0
    small = cv2.resize(free.astype(np.float32), (max(1, round(w / f)), max(1, round(h / f))), interpolation=cv2.INTER_AREA)
    return small >= 0.999, f


def _nearest_free(free: np.ndarray, p: tuple[int, int]) -> tuple[int, int] | None:
    ys, xs = np.nonzero(free)
    if not len(xs):
        return None
    i = int(np.argmin((xs - p[0]) ** 2 + (ys - p[1]) ** 2))
    return int(xs[i]), int(ys[i])


def _dijkstra(free: np.ndarray, cost: np.ndarray, a: tuple[int, int], b: tuple[int, int]) -> list[tuple[int, int]] | None:
    h, w = free.shape
    best = np.full((h, w), np.inf)
    came = np.full((h, w), -1, np.int64)
    best[a[1], a[0]] = 0.0
    todo = [(0.0, a[0], a[1])]
    steps = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
             (1, 1, math.sqrt(2)), (1, -1, math.sqrt(2)), (-1, 1, math.sqrt(2)), (-1, -1, math.sqrt(2))]
    while todo:
        d, x, y = heapq.heappop(todo)
        if (x, y) == b:
            break
        if d > best[y, x]:
            continue
        for dx, dy, length in steps:
            nx, ny = x + dx, y + dy
            if not (0 <= nx < w and 0 <= ny < h) or not free[ny, nx]:
                continue
            if dx and dy and not (free[y, nx] and free[ny, x]):  # 斜着走不能从两块墙的缝里挤过去
                continue
            nd = d + length * cost[ny, nx]
            if nd < best[ny, nx]:
                best[ny, nx], came[ny, nx] = nd, y * w + x
                heapq.heappush(todo, (nd, nx, ny))
    if not np.isfinite(best[b[1], b[0]]):
        return None
    path, i = [b], came[b[1], b[0]]
    while i >= 0:
        path.append((int(i % w), int(i // w)))
        i = came[i // w, i % w]
    return path[::-1]


def route(img: np.ndarray, start: Box, goal: Box) -> list[Point] | None:
    """从 start 框中心沿能走的地方到 goal 框中心的路（图上的像素点，起点、拐点、终点）；走不通回 None。"""
    import cv2
    free, f = _shrink(free_space(img, [start, goal]))
    centre = lambda b: (min(free.shape[1] - 1, int((b[0] + b[2]) / 2 / f)),  # noqa: E731
                        min(free.shape[0] - 1, int((b[1] + b[3]) / 2 / f)))
    a, b = _nearest_free(free, centre(start)), _nearest_free(free, centre(goal))
    if a is None or b is None:
        return None
    clear = cv2.distanceTransform(free.astype(np.uint8), cv2.DIST_L2, 3)
    cost = 1.0 + CENTER / np.maximum(clear, 0.5)
    cells = _dijkstra(free, cost, a, b)
    if cells is None:
        return None
    line = cv2.approxPolyDP(np.array(cells, np.int32).reshape(-1, 1, 2), SIMPLIFY, False).reshape(-1, 2)
    return [((x + 0.5) * f, (y + 0.5) * f) for x, y in line.tolist()]


def turns(path: list[Point]) -> int:
    """路上拐了几个弯（方向变了 30° 以上的点）。"""
    n = 0
    for p, q, r in zip(path, path[1:], path[2:], strict=False):
        a1, a2 = math.atan2(q[1] - p[1], q[0] - p[0]), math.atan2(r[1] - q[1], r[0] - q[0])
        n += abs((a2 - a1 + math.pi) % (2 * math.pi) - math.pi) > math.radians(30)
    return n
