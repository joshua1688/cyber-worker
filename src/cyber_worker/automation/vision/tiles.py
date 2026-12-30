"""格子（tile grid）：一块画面是不是一格一格排好的图（选图验证的九宫格 / 十六宫格、相册、商品宫格）。

不靠模型，看画面的样子：格子之间是一条条很窄的缝，露出来的是底色（一整条）；格子里是图（照片里一片天、一段路
也不是底色）。按行看、按列看，把「不是一整条底色」的一段段切出来，挑出连着的、一样高（一样宽）的几段，就是格子。
一张大图切成的格子（十六宫格）缝很细，也一样认。认不出来就是 None，调用方照旧按东西圈。
"""
from __future__ import annotations

from itertools import pairwise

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
    by_gaps = best_square or best
    by_lines = line_grid(img)  # 一张大图上画的细线：缝看着像底色（发白的天）时按缝切会切错，两种都算，取格子多的
    if by_lines and (by_gaps is None or len(by_lines) > len(by_gaps)):
        return by_lines
    return by_gaps


LINE_DIFF = 18     # 细线比两边（隔 LINE_SIDE 像素）亮或暗这么多，这一点算线上
LINE_SIDE = 3
LINE_FILL = 0.5    # 一行（一列）里这么多点在线上（线压在很亮的天上时看不出来，只算一半），就是一条贯穿的分隔线
LINE_PEAK = 3.0    # 一行要比所有行的中位数高这么多倍才算线
LINE_WEAK = 0.2    # 线大半压在发白的地方时只看得见这么多：单看不算，和别的线等距排成一排才算（等距本身就是证据）
LINE_MERGE = 4     # 挨得这么近的几条线算一条（线有一两像素宽）


def _line_rows(gray: np.ndarray, fill: float = LINE_FILL) -> list[float]:
    """贯穿整块的横向细线（一张大图上画出的格子线）的位置：比上下两边都亮（或都暗）的一行。"""
    g = gray.astype(np.float32)
    d = LINE_SIDE
    mid, up, down = g[d:-d], g[:-2 * d], g[2 * d:]
    bright = (mid - up > LINE_DIFF) & (mid - down > LINE_DIFF)
    dark = (up - mid > LINE_DIFF) & (down - mid > LINE_DIFF)
    score = np.maximum(bright.mean(axis=1), dark.mean(axis=1))
    floor = LINE_PEAK * float(np.median(score))  # 线是突出的那几行；满是噪点的图每行都差不多高，不算线
    rows = [i + d for i, v in enumerate(score) if v >= fill and v >= floor]
    merged: list[list[int]] = []
    for r in rows:
        if merged and r - merged[-1][-1] <= LINE_MERGE:
            merged[-1].append(r)
        else:
            merged.append([r])
    return [sum(m) / len(m) for m in merged]


def _even(lines: list[float], size: int, given: float | None = None) -> list[tuple[int, int]] | None:
    """等距的几条线切出的一排格子 [(开始, 结束)]：里面的线等距，外边一格的宽也一样（最外面那条边可以没有线）。
    given：间距已经知道（另一个方向量出来的，格子是正方形）时，一条看得见的线就够了。"""
    best = None
    pairs = [(i, i, given) for i in range(len(lines))] if given else \
        [(i, j, lines[j] - lines[i]) for i in range(len(lines)) for j in range(i + 1, len(lines))]
    for i, j, step in pairs:
        if step < MIN_CELL * size:
            continue
        seq = [lines[i]]
        for x in lines[j + (1 if given else 0):]:
            if abs(x - (seq[-1] + step)) <= SAME * step:
                seq.append(x)
        first, last = seq[0] - step, seq[-1] + step  # 两头各补一格
        if first < -SAME * step or last > size + SAME * step:
            continue
        before, after = [], []
        while first - step >= -SAME * step:  # 线压在发白处看不见的那几条：按同样的间距一直补到边
            before.insert(0, first)
            first -= step
        while last + step <= size + SAME * step:
            after.append(last)
            last += step
        edges = [first, *before, *seq, *after, last]
        if MIN_SIDE <= len(edges) - 1 <= MAX_SIDE and (best is None or len(edges) > len(best)):
            best = edges
    if best is None:
        return None
    return [(max(0, round(a)), min(size, round(b))) for a, b in pairwise(best)]


def line_grid(img: np.ndarray) -> list[Box] | None:
    """一整张图上用细线画出的格子（只画了线、线下面还是图，没有露底色的缝）：按等距、贯穿整块的细线切。"""
    import cv2
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    for fill in (LINE_FILL, LINE_WEAK):  # 先要清楚的线；不够再放宽，靠等距、横竖一样多把关
        lr, lc = _line_rows(gray, fill), _line_rows(gray.T, fill)
        rows, cols = _even(lr, h), _even(lc, w)
        if cols and not rows and lr:  # 横线大多看不见：格子是正方形，按竖向量出的间距切
            rows = _even(lr, h, cols[0][1] - cols[0][0])
        if rows and not cols and lc:
            cols = _even(lc, w, rows[0][1] - rows[0][0])
        if rows and cols and len(rows) == len(cols):
            return [(c0, r0, c1, r1) for r0, r1 in rows for c0, c1 in cols]
    return None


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


SPLIT_SHARE = 0.5  # 这么多格子里面还有一整条贯穿的底色缝：格子认粗了（一格里其实是好几块），不算宫格
EDGE_IN = 3       # 看格子里面时四边各让这么多像素（格子边上常留着一两像素缝）
LIKE_CELL = 1.3   # 格子外面的东西宽高都在一格的这么多倍以内，算「和一格一样的东西」
OUTSIDE_MAX = 1   # 格子外面这样的东西超过这么多个：格子只是一大片同样东西里的一部分（上面还有几排砖）


def whole_grid(img: np.ndarray, cells: list[Box] | None) -> bool:
    """认出来的格子是不是这一块的宫格（选图题、相册），而不是一排排砖块里认出的一部分：
    格子外面没有好几个和一格一样大的东西；格子里面也没有再被底色缝隔开（认粗了，一格里看得到砖缝）。
    题目那一条、按钮大小和格子差得远，不影响。"""
    if not cells or img.ndim != 3:
        return False
    import cv2
    ground = _ground(img)
    split = 0
    for x0, y0, x1, y1 in cells:
        inner = img[int(y0) + EDGE_IN:int(y1) - EDGE_IN, int(x0) + EDGE_IN:int(x1) - EDGE_IN]
        if min(inner.shape[:2]) < 2 * EDGE_IN:
            continue
        if (~_content(inner, ground, 1)).any() or (~_content(inner, ground, 0)).any():
            split += 1
    if split > len(cells) * SPLIT_SHARE:
        return False
    stuff = (np.abs(img.astype(np.float32) - ground).max(axis=2) > GROUND_DIFF).astype(np.uint8)
    x0, y0 = int(min(c[0] for c in cells)), int(min(c[1] for c in cells))
    x1, y1 = int(max(c[2] for c in cells)), int(max(c[3] for c in cells))
    stuff[y0:y1, x0:x1] = 0
    cw = float(np.median([c[2] - c[0] for c in cells]))
    ch = float(np.median([c[3] - c[1] for c in cells]))
    _n, _labels, stats, _centres = cv2.connectedComponentsWithStats(stuff, connectivity=4)
    like = sum(1 for _x, _y, w, h, _a in stats[1:]
               if cw / LIKE_CELL <= w <= cw * LIKE_CELL and ch / LIKE_CELL <= h <= ch * LIKE_CELL)
    return like <= OUTSIDE_MAX


def grid_words(cells: list[Box]) -> str:
    """几行几列、一共几格（告诉模型用的，免得它把 4×4 也叫九宫格）：按格子中心的高低分行。"""
    rows: list[float] = []
    for c in cells:
        mid = (c[1] + c[3]) / 2
        if not any(abs(mid - r) < (c[3] - c[1]) / 2 for r in rows):
            rows.append(mid)
    n, r = len(cells), max(1, len(rows))
    return f"{r} 行 {n // r} 列，一共 {n} 格" if n % r == 0 else f"一共 {n} 格"
