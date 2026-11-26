"""格子（tile grid）：一块画面是不是一格一格排好的图（选图验证的九宫格 / 十六宫格、相册、商品宫格）。

不靠模型，看画面的样子：格子之间是一条条很窄的缝，露出来的是底色（一整条）；格子里是图（照片里一片天、一段路
也不是底色）。按行看、按列看，把「不是一整条底色」的一段段切出来，挑出连着的、一样高（一样宽）的几段，就是格子。
一张大图切成的格子（十六宫格）缝很细，也一样认。认不出来就是 None，调用方照旧按东西圈。
"""
from __future__ import annotations

import numpy as np

Box = tuple[int, int, int, int]  # 左, 上, 右, 下（这块画面里的像素）

GROUND_DIFF = 18   # 和底色每个通道都差不到这么多，算底色
GAP_FILL = 0.85    # 一行（一列）里底色占到这么多，就是缝（不是内容）
GAP_MAX = 0.06     # 格子之间的缝最宽占这块的比例
SAME = 0.06        # 几格的高（宽）彼此相差在这个比例以内算一样（格子都是一样大的，标题栏常只差一成）
MIN_SIDE, MAX_SIDE = 2, 6  # 一行 / 一列有几格
MIN_CELL = 0.08    # 一格至少占这块高（宽）的比例：标题、按钮里一行行的字不算格子
SQUARE = 0.15      # 一格的宽高比和 1 相差在这以内算正方形
CHAINS = 6         # 每个方向最多试几种排法


def _ground(img: np.ndarray) -> np.ndarray:
    """底色：这块四条边上最多的那种颜色（格子之间的缝就是露出来的底色）。"""
    edge = np.concatenate([img[0], img[-1], img[:, 0], img[:, -1]]).reshape(-1, img.shape[2] if img.ndim == 3 else 1)
    vals, counts = np.unique((edge // 8).astype(np.int32), axis=0, return_counts=True)
    return vals[np.argmax(counts)].astype(np.float32) * 8 + 4


def _content(img: np.ndarray, ground: np.ndarray, axis: int) -> np.ndarray:
    """按行（axis=1）或按列（axis=0）：这一行 / 列是不是有内容（不全是底色）。缝是一整条底色。"""
    near = np.abs(img.astype(np.float32) - ground).max(axis=2) <= GROUND_DIFF if img.ndim == 3 else \
        np.abs(img.astype(np.float32) - ground[0]) <= GROUND_DIFF
    return near.mean(axis=axis) < GAP_FILL


def _runs(on: np.ndarray) -> list[tuple[int, int]]:
    """True 连起来的一段段：[(开始, 结束)]，结束不含。"""
    out, start = [], None
    for i, v in enumerate(on):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(on)))
    return out


def _chains(runs: list[tuple[int, int]], size: int) -> list[list[tuple[int, int]]]:
    """所有说得通的「一排格子」：连着的、一样长、中间只隔一条窄缝的几段，几格多的排前面。一格里面也可能有一段
    颜色一样的（一张大图切成的十六宫格，上面一排常是一片天）：几段加起来正好一格长，就并成一格。"""
    gap, least = GAP_MAX * size, MIN_CELL * size
    found: list[list[tuple[int, int]]] = []
    units = sorted({r[1] - r[0] for r in runs if r[1] - r[0] >= least})
    for i in range(len(runs)):
        for unit in units:
            cells, j = [], i
            while j < len(runs):
                s, e, k = runs[j][0], runs[j][1], j
                while e - s < unit * (1 - SAME) and k + 1 < len(runs) and runs[k + 1][1] - s <= unit * (1 + SAME):
                    k += 1
                    e = runs[k][1]
                if abs((e - s) - unit) > SAME * unit or (cells and s - cells[-1][1] > gap):
                    break
                cells.append((s, e))
                j = k + 1
            if MIN_SIDE <= len(cells) <= MAX_SIDE and cells not in found:
                found.append(cells)
    return sorted(found, key=len, reverse=True)


def find_tiles(img: np.ndarray) -> list[Box] | None:
    """这块画面里的格子，按行从左到右、从上到下：[(左, 上, 右, 下)]。不是格子就是 None。
    格子之间的缝是一整条底色：先按行找，再只在那几行里按列找，列定了再只在那几列里重找一遍行；
    行和列互相印证，选格子最多、而且格子差不多是正方形的（选图题、相册都是）；没有正方形的才要不是正方形的。"""
    if img.ndim != 3:
        return None
    h, w = img.shape[:2]
    if h < 40 or w < 40:
        return None
    ground = _ground(img)
    best, best_square = None, None
    for rows in _chains(_runs(_content(img, ground, 1)), h)[:CHAINS]:
        band = img[rows[0][0]:rows[-1][1]]
        for cols in _chains(_runs(_content(band, ground, 0)), w)[:CHAINS]:
            again = _chains(_runs(_content(img[:, cols[0][0]:cols[-1][1]], ground, 1)), h)
            final = next((r for r in again if r[0][0] >= rows[0][0] - GAP_MAX * h and len(r) >= len(rows)), rows)
            cells = [(c0, r0, c1, r1) for r0, r1 in final for c0, c1 in cols]
            ratio = (cols[0][1] - cols[0][0]) / max(1, final[0][1] - final[0][0])
            if best is None or len(cells) > len(best):
                best = cells
            if abs(ratio - 1) <= SQUARE and (best_square is None or len(cells) > len(best_square)):
                best_square = cells
    return best_square or best


def numbered(img: np.ndarray, cells: list[Box]) -> np.ndarray:
    """每格左上角标上编号（1 开始，按行），给模型看：白底黑字的小方块，再小的格子也看得清。"""
    import cv2
    out = img.copy()
    side = max(14, int(min(c[3] - c[1] for c in cells) * 0.22))
    for i, (x0, y0, _, _) in enumerate(cells, 1):
        text = str(i)
        scale = side / 30
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
        cv2.rectangle(out, (x0 + 3, y0 + 3), (x0 + 9 + tw, y0 + 9 + th), (255, 255, 255), -1)
        cv2.putText(out, text, (x0 + 6, y0 + 6 + th), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 2, cv2.LINE_AA)
    return out
