"""截图先定宽高：框收到贴着内容，再往外留一点边（padding）。只看像素，不认是什么程序。"""
from __future__ import annotations

import numpy as np

MARGIN = 8       # 点：四边各留这么多，界面间距通行的 8 点网格
SAME = 10.0      # 每个像素和底色差不到这么多就算底色
SPECKS = 0.004   # 一行里有这么一点点不是底色的也算空白（抗锯齿、噪点）
WHOLE_VIEW = 0.95  # 框占了整个画面的这么多：截的是整个窗口、全屏，不收边
BLOCK_PAD = 40   # 点：字到它所在那块（气泡、色块）的边最多这么远，再远就当认不出边
SHRINK_MAX = 0.4  # 一条边最多往里收这么多：再多多半是把底色认错了

Box = tuple[float, float, float, float]  # 左、上、右、下（0–1）


def cut(img: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
    H, W = img.shape[:2]
    x0, y0 = max(0, round(box[0] * W)), max(0, round(box[1] * H))
    x1, y1 = min(W, round(box[2] * W)), min(H, round(box[3] * H))
    return img[y0:y1, x0:x1]


def _blank(line: np.ndarray, ground: np.ndarray) -> bool:
    """这一行（列）全是底色。"""
    off = np.abs(line.astype(np.float32) - ground).max(axis=-1) > SAME
    return bool(off.mean() <= SPECKS)


def _ground(img: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray | None:
    """框外面紧挨着的那一圈的颜色；一圈里大半不是同一个颜色就说不出底色。"""
    h, w = img.shape[:2]
    rings = [img[max(0, y0 - 1):y0, x0:x1], img[y1:y1 + 1, x0:x1], img[y0:y1, max(0, x0 - 1):x0], img[y0:y1, x1:x1 + 1]]
    sides = [r.reshape(-1, img.shape[2]) for r in rings if r.size]
    ring = np.concatenate(sides or [np.zeros((0, img.shape[2]))]).astype(np.float32)
    if not len(ring):
        return None
    ground = np.median(ring, axis=0)
    near = (np.abs(ring - ground).max(axis=-1) <= SAME).mean()
    return ground if near >= 0.5 and h and w else None


def fit_box(img: np.ndarray, box: Box, scale: float) -> Box:
    """框（0–1）收到贴着内容，再往外留 MARGIN；往外只走空白，碰到旁边的东西就停。底色说不准就原样不动；
    框的就是整个画面（窗口、全屏）也不动：那要的是原样。"""
    if box[2] - box[0] >= WHOLE_VIEW and box[3] - box[1] >= WHOLE_VIEW:
        return box
    h, w = img.shape[:2]
    x0, y0 = max(0, round(box[0] * w)), max(0, round(box[1] * h))
    x1, y1 = min(w, round(box[2] * w)), min(h, round(box[3] * h))
    if x1 - x0 < 2 or y1 - y0 < 2 or (ground := _ground(img, x0, y0, x1, y1)) is None:
        return box
    most_x, most_y = int((x1 - x0) * SHRINK_MAX), int((y1 - y0) * SHRINK_MAX)
    a, b, c, d = x0, y0, x1, y1
    while a - x0 < most_x and _blank(img[y0:y1, a], ground):
        a += 1
    while x1 - c < most_x and _blank(img[y0:y1, c - 1], ground):
        c -= 1
    while b - y0 < most_y and _blank(img[b, a:c], ground):
        b += 1
    while y1 - d < most_y and _blank(img[d - 1, a:c], ground):
        d -= 1
    pad = round(MARGIN * scale)
    left, top, right, bottom = a, b, c, d
    while a - left < pad and left > 0 and _blank(img[b:d, left - 1], ground):
        left -= 1
    while right - c < pad and right < w and _blank(img[b:d, right], ground):
        right += 1
    while b - top < pad and top > 0 and _blank(img[top - 1, a:c], ground):
        top -= 1
    while bottom - d < pad and bottom < h and _blank(img[bottom, a:c], ground):
        bottom += 1
    return left / w, top / h, right / w, bottom / h


def content_columns(img: np.ndarray, scale: float, skip_right: int = 0) -> tuple[int, int]:
    """这几行里内容从第几列到第几列，两边各留 MARGIN。底色 = 出现最多的颜色；skip_right：最右边这么多列是滚动条，不看。
    全是空白、内容铺满就是整个宽。"""
    h, w = img.shape[:2]
    seen = img[:, :max(1, w - skip_right)]
    if not h:
        return 0, w
    edge = np.concatenate([seen[:, :2].reshape(-1, img.shape[2]), seen[:, -2:].reshape(-1, img.shape[2])]).astype(np.float32)
    ground = np.median(edge, axis=0)
    off = np.abs(seen.astype(np.float32) - ground).max(axis=-1) > SAME
    cols = np.flatnonzero(off.mean(axis=0) > SPECKS)
    if not len(cols):
        return 0, w
    pad = round(MARGIN * scale)
    return max(0, int(cols[0]) - pad), min(w, int(cols[-1]) + 1 + pad)


def pane_columns(img: np.ndarray, box: tuple[int, int, int, int], moved: np.ndarray, bar_wide: int,
                 scale: float) -> tuple[int, int, bool]:
    """自己能滚的小框，有效的是第几列到第几列（像素），和最右边是不是有滚动条（有就不算在内）。
    box：滚一下在变的那块；moved：那一下里哪些像素变了（和 img 一样大）。往外量到框的边为止，量不到边就只留 MARGIN。"""
    x0, y0, x1, y1 = box
    runs = np.flatnonzero(np.diff(np.r_[0, moved[y0:y1, x0:x1].any(axis=0).astype(np.int8), 0]))
    starts, ends = runs[::2] + x0, runs[1::2] + x0
    pane = img[y0:y1].astype(np.float32)
    # 滚动条：最右边单独一窄条在变，和左边的内容隔着一段不变的
    bar = len(starts) > 1 and ends[-1] - starts[-1] <= bar_wide and starts[-1] > (x0 + x1) / 2
    right = int(ends[-2]) if bar else x1
    ground = np.median(pane[:, x0:right].reshape(-1, img.shape[2]), axis=0)
    pad, far = round(MARGIN * scale), max(1, (right - x0) // 4)

    def walk(at: int, step: int, stop: int) -> int:
        n = 0
        while n < far and at + n * step != stop and _blank(pane[:, at + n * step], ground):
            n += 1
        return n if n < far else pad

    left = max(0, x0 - walk(x0 - 1, -1, -1))
    stop = int(starts[-1]) if bar else img.shape[1]
    return left, min(stop, right + walk(right, 1, stop)), bool(bar)


def block_rows(img: np.ndarray, top: int | None, bottom: int | None, scale: float,
               skip_right: int = 0) -> tuple[int | None, int | None]:
    """认字给的是字的上下边；先往外找到这块（气泡、色块）自己的边，再留 MARGIN，碰到旁边的东西就停。None 照样是 None。"""
    seen = img[:, :max(1, img.shape[1] - skip_right)]
    sides = np.concatenate([seen[:, :2].reshape(-1, img.shape[2]), seen[:, -2:].reshape(-1, img.shape[2])]).astype(np.float32)
    if not len(sides):
        return top, bottom
    ground = np.median(sides, axis=0)
    blank = (np.abs(seen.astype(np.float32) - ground).max(axis=-1) > SAME).mean(axis=1) <= SPECKS
    pad, reach = round(MARGIN * scale), round(BLOCK_PAD * scale)

    def outward(rows: np.ndarray) -> int:
        """rows：从字的边往外一行行是不是空白。回往外走几行。"""
        empty = np.flatnonzero(rows[:reach])
        if not len(empty):  # 一直不是空白：走到头了就到头，不然认不出这块的边
            return len(rows) if len(rows) < reach else pad
        edge = int(empty[0])
        room = np.flatnonzero(~rows[edge:edge + pad])
        return edge + (int(room[0]) if len(room) else min(pad, len(rows) - edge))

    return (None if top is None else top - outward(blank[:max(0, top)][::-1]),
            None if bottom is None else bottom + outward(blank[max(0, bottom):]))
