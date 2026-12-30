"""click_look 在格子画面（tile grid）里按格子点：写明了格子号就点那几格；要点的东西跨了好几格就按格子挑。

按东西圈出的框跨好几格时，框的中心只落在其中一格（常是已经点过的那格），一样东西的几部分永远选不全。
"""
from __future__ import annotations

import re

from cyber_worker.automation.vision.tiles import Box, grid_words

SPAN_SHARE = 0.15  # 框盖住一格的这么多（按那一格的面积算），才算跨到了这一格
INSIDE_SHARE = 0.7  # 框有这么多落在格子区域里，才算格子里的东西（格子外的按钮压到一点格子不算）
MOST_SHARE = 0.5  # 一样东西按格子挑出了超过这么多的格子：挑错了，不信

_ROW_COL = re.compile(r"第?\s*(\d+)\s*行\s*第?\s*(\d+)\s*列")
_NTH = re.compile(r"第\s*(\d+)\s*格")


def columns(cells: list[Box]) -> int:
    """一行几格：和第一格同一行（中心高低差不到半格）的有几格。"""
    top = (cells[0][1] + cells[0][3]) / 2
    return sum(1 for c in cells if abs((c[1] + c[3]) / 2 - top) < (c[3] - c[1]) / 2)


def numbers(given, look: str, cells: list[Box]) -> list[int]:
    """写明要点的格子号：参数 cells（[3, 7]），或 look 里写的「第 3 行第 2 列」「第 7 格」。没写回 []。"""
    n, cols = len(cells), columns(cells)
    out: list[int] = []
    if isinstance(given, list):
        out = [int(x) for x in given if isinstance(x, int | float) and not isinstance(x, bool)]
    if not out:
        out = [(int(r) - 1) * cols + int(c) for r, c in _ROW_COL.findall(look) if 1 <= int(c) <= cols]
        out += [int(x) for x in _NTH.findall(_ROW_COL.sub("", look))]
    return list(dict.fromkeys(i for i in out if 1 <= i <= n))


def rows(cells: list[Box]) -> int:
    """几行：中心高低差不到半格的算同一行。"""
    centres = sorted((c[1] + c[3]) / 2 for c in cells)
    half = min(c[3] - c[1] for c in cells) / 2
    count, last = 0, None
    for y in centres:
        if last is None or y - last >= half:
            count, last = count + 1, y
    return count


def inside_share(box: tuple[float, float, float, float], cells: list[Box], shape: tuple[int, ...]) -> float:
    """框（这一块的比例 0–1）有多少落在格子区域（所有格子外围的长方形）里。"""
    h, w = shape[:2]
    x0, t, r, b = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    gx0, gt = min(c[0] for c in cells), min(c[1] for c in cells)
    gr, gb = max(c[2] for c in cells), max(c[3] for c in cells)
    inter = max(0.0, min(r, gr) - max(x0, gx0)) * max(0.0, min(b, gb) - max(t, gt))
    area = max(1e-9, (r - x0) * (b - t))
    return inter / area


def spans_grid(box: tuple[float, float, float, float], cells: list[Box], shape: tuple[int, ...]) -> bool:
    """按东西圈出的框是格子题里一样跨了好几格的东西：至少两行的格子（九宫格这种，不是一排牌、一排按钮）、
    框大部分在格子里、又盖住了不止一格。"""
    return rows(cells) >= 2 and inside_share(box, cells, shape) >= INSIDE_SHARE and spanned(box, cells, shape) > 1


def too_many(picked: list[int], cells: list[Box]) -> bool:
    """一样东西挑出了一大半的格子：多半挑错了。"""
    return len(picked) > MOST_SHARE * len(cells)


def spanned(box: tuple[float, float, float, float], cells: list[Box], shape: tuple[int, ...]) -> int:
    """按东西圈出的框（这一块的比例 0–1）盖住了几格。"""
    h, w = shape[:2]
    x0, t, r, b = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    count = 0
    for c0, r0, c1, r1 in cells:
        inter = max(0.0, min(r, c1) - max(x0, c0)) * max(0.0, min(b, r1) - max(t, r0))
        if inter >= SPAN_SHARE * (c1 - c0) * (r1 - r0):
            count += 1
    return count


def cell_boxes(picked: list[int], cells: list[Box], shape: tuple[int, ...]) -> list[tuple[float, float, float, float]]:
    """挑出的格子 → 这一块里的比例框，和按东西圈出的框一样往下点。"""
    h, w = shape[:2]
    return [(c[0] / w, c[1] / h, c[2] / w, c[3] / h) for c in (cells[i - 1] for i in picked)]


def summary(look: str, cells: list[Box], chosen: list[int], *, how: str, background: list[int], dead: int,
            rounds: int, more: list[int], cycling: list[str], changed: bool, partial: bool, swap_rounds: int) -> str:
    """按格子点完以后告诉模型的话。partial：只点了写明的那几格 / 一样东西占的那几格，不代表整题选完了。"""
    tail = ""
    if rounds:
        tail = (f"；点过的格子换了新图，又看了 {rounds} 轮" +
                (f"，新图里又选了第 {'、'.join(map(str, more))} 格" if more else "，新图里没有要选的"))
    if cycling:
        finished = f"。停下了，在打转：{'；'.join(cycling)}。别再点这一格，看清它现在是不是已经选上，选上了就直接提交"
    elif changed:
        finished = f"。换了 {swap_rounds} 轮还在出新图，再用 click_look 看一次"
    elif partial:
        finished = "。题目要的别的格子还没选的话接着按格子号点（cells），都选上了再提交"
    else:
        finished = "。现在没有要选的了，这一题选完了：直接提交（点「验证」「下一步」这类按钮），不用回头再查"
    aside = (f"；第 {'、'.join(map(str, background))} 格背景里也有一点，那格主要画的是别的，没选"
             "（题目要算上就再点）" if background else "")
    return (f"按格子判断「{look}」（{grid_words(cells)}，{how}）：选了第 {'、'.join(map(str, chosen))} 格" + aside
            + (f"，其中 {dead} 格点了没有变化（可能没点上，可以再点）" if dead else "") + tail + finished)
