"""拼图还原（jigsaw solving）：一张图切成格子、被打乱了（换了两块、换了好几块都行），按相邻两格的接缝
连不连贯（edge compatibility）算出每一块原本该在哪一格。从现在的摆法出发，每次做一个让整张图接缝代价
降得最多的对调，降不下去为止（局部搜索）；降得够多、每一步都明显比别的对调好，才算有把握。"""

from __future__ import annotations

from itertools import combinations

import numpy as np

INSET = 2  # 每格四边往里缩这么多像素再取边（格子边上常有一圈缝、阴影）
GAIN = 0.15  # 拼好以后整张图的接缝代价至少降这么多（比例）
STEP = 0.02  # 一次对调降不到这么多（比例）就不再调了
LEAD = 0.03  # 第一次对调要比第二好的对调再低这么多（比例），才算有把握


def _tiles(img: np.ndarray, cells: list[tuple]) -> list[np.ndarray] | None:
    """每一格裁出来、缩成一样大（浮点、三通道）。"""
    import cv2
    out = []
    for x0, y0, x1, y1 in cells:
        t = img[int(y0) + INSET:int(y1) - INSET, int(x0) + INSET:int(x1) - INSET]
        if t.shape[0] < 6 or t.shape[1] < 6:
            return None
        out.append(t)
    h = int(np.median([t.shape[0] for t in out]))
    w = int(np.median([t.shape[1] for t in out]))
    return [cv2.resize(t, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32).reshape(h, w, -1) for t in out]


def _layout(cells: list[tuple]) -> tuple[list[tuple[int, int]], list[tuple[int, int]]] | None:
    """格子（按行从左到右、从上到下）里谁和谁左右相邻、上下相邻（下标对）。"""
    ys = sorted({round((c[1] + c[3]) / 2) for c in cells})
    rows: list[list[int]] = []
    for i, c in sorted(enumerate(cells), key=lambda ic: ((ic[1][1] + ic[1][3]) / 2, ic[1][0])):
        mid = (c[1] + c[3]) / 2
        if rows and abs(mid - (cells[rows[-1][0]][1] + cells[rows[-1][0]][3]) / 2) < (c[3] - c[1]) / 2:
            rows[-1].append(i)
        else:
            rows.append([i])
    if not ys or len({len(r) for r in rows}) != 1:
        return None  # 不是整齐的一格一格
    rows = [sorted(r, key=lambda i: cells[i][0]) for r in rows]
    across = [(r[j], r[j + 1]) for r in rows for j in range(len(r) - 1)]
    down = [(rows[i][j], rows[i + 1][j]) for i in range(len(rows) - 1) for j in range(len(rows[0]))]
    return across, down


def _seam(a: np.ndarray, b: np.ndarray) -> float:
    """a 在左、b 在右时接缝有多不连贯：拿 a 最右两列往外推一列，和 b 最左一列比（两边各推一次取平均）。"""
    guess_b = 2 * a[:, -1] - a[:, -2]
    guess_a = 2 * b[:, 0] - b[:, 1]
    return float(np.abs(guess_b - b[:, 0]).mean() + np.abs(guess_a - a[:, -1]).mean()) / 2


def _second(m: np.ndarray, axis: int) -> np.ndarray:
    """每一行（axis=1）或每一列（axis=0）除了对角线以外第二小的值。"""
    big = m + np.eye(len(m)) * 1e12
    return np.asarray(np.sort(big, axis=axis).take(1, axis=axis))


def _costs(img: np.ndarray, cells: list[tuple]):
    """每两块左右放、上下放的相对接缝代价，和格子的相邻关系。"""
    tiles = _tiles(img, cells)
    lay = _layout(cells)
    if tiles is None or lay is None or len(tiles) < 3:
        return None
    n = len(tiles)
    lr = np.zeros((n, n))  # lr[i, j]：i 放左边、j 放右边的接缝代价
    tb = np.zeros((n, n))  # tb[i, j]：i 在上、j 在下
    for i in range(n):
        for j in range(n):
            if i != j:
                lr[i, j] = _seam(tiles[i], tiles[j])
                tb[i, j] = _seam(np.rot90(tiles[i]), np.rot90(tiles[j]))  # 逆时针转 90°：上下接缝变成左右
    # 相对接缝分：这一条接缝比这块在这一边最合适的别的邻居差多少（图本来就花、本来就平的都一样看待）
    lr = lr / (_second(lr, axis=1)[:, None] + _second(lr, axis=0)[None, :] + 1e-6) * 2
    tb = tb / (_second(tb, axis=1)[:, None] + _second(tb, axis=0)[None, :] + 1e-6) * 2
    return lr, tb, lay


def arrange(img: np.ndarray, cells: list[tuple]) -> list[int] | None:
    """每一格该放现在第几格的那块（下标，0 开始；原样不动就是 0, 1, 2…）。看不出来回 None。"""
    got = _costs(img, cells)
    if got is None:
        return None
    lr, tb, (across, down) = got
    n = len(lr)

    def cost(perm: list[int]) -> float:
        return float(sum(lr[perm[a], perm[b]] for a, b in across) + sum(tb[perm[a], perm[b]] for a, b in down))
    perm = list(range(n))
    start = now = cost(perm)
    for _ in range(n):  # 每一步做一个最好的对调；n 块最多要 n - 1 步
        tries = []
        for i, j in combinations(range(n), 2):
            p = perm[:]
            p[i], p[j] = p[j], p[i]
            tries.append((cost(p), i, j))
        tries.sort()
        best = tries[0][0]
        if best >= now or (now - best) / start < STEP:
            break
        second = tries[1][0] if len(tries) > 1 else now
        if perm == list(range(n)) and (second - best) / start < LEAD:
            return None  # 第一步就有好几种对调差不多：拿不准
        _, i, j = tries[0]
        perm[i], perm[j] = perm[j], perm[i]
        now = best
    if start <= 0 or (start - now) / start < GAIN:
        return None
    return perm


def swapped_pair(img: np.ndarray, cells: list[tuple]) -> tuple[int, int] | None:
    """只换了两块时是哪两块（格子号，1 开始）；不是正好两块、看不出来回 None。"""
    perm = arrange(img, cells)
    off = [i for i, t in enumerate(perm or []) if t != i]
    return (off[0] + 1, off[1] + 1) if len(off) == 2 else None
