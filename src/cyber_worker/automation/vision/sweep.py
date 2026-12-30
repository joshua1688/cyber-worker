"""扫一遍挑最对的（parameter sweep + pick）：一个滑块调着一块画面（转图、对圈、调颜色……），按住从头滑到尾，
一路截下这块画面，拼成一张带编号的小图（contact sheet）交给看图的模型挑最对的一格；再在它前后细扫一遍。
这里只管位置怎么取、图怎么拼；按住拖、截图、问模型在 automation/agent/tools/sweep.py。
"""

from __future__ import annotations

import numpy as np

COARSE = 24  # 第一遍把整条滑轨分成这么多段（一圈 360° 的转图题一段 15°）
FINE = 8  # 第二遍在挑中那一格前后各 REACH 段里再分这么多段
REACH = 1.5  # 第一遍可能挑偏一格多：第二遍往前后各看这么多段
TILE = 168  # 拼图里每一格的边长（像素）
GAP = 6  # 格子之间的空隙


def coarse(top: float = 1.0) -> list[float]:
    """第一遍的位置：从 0 到 top（滑轨实际到头的地方），两头都取。"""
    return [top * i / COARSE for i in range(COARSE + 1)]


def fine(around: float, top: float = 1.0) -> list[float]:
    """第二遍的位置：第一遍挑中的那一点前后各 REACH 段，分得更细（出了滑轨的不取）。"""
    span = REACH * top / COARSE
    out = [around - span + 2 * span * i / FINE for i in range(FINE + 1)]
    return [p for p in out if -1e-9 <= p <= top + 1e-9]


def distinct(crops: list[np.ndarray], same: float = 2.0) -> list[int]:
    """去掉和前一张几乎一样的（滑块已经顶到头、画面不再变）：返回留下的下标。"""
    keep: list[int] = []
    for i, c in enumerate(crops):
        if keep and c.shape == crops[keep[-1]].shape and \
                float(np.abs(c.astype(np.int16) - crops[keep[-1]].astype(np.int16)).mean()) < same:
            continue
        keep.append(i)
    return keep


def sheet(crops: list[np.ndarray], guides: bool = False, side: int = TILE, numbered: bool = True) -> np.ndarray:
    """几张同样大小的截图拼成一张，按行排，每格左上角标编号（1 开始）。
    guides：每格画几条淡淡的水平、竖直参考线（像取景框里的水平线），看正没正、歪了多少更容易比。
    side：每格的边长；numbered：标不标编号（只放一张放大看时不标）。"""
    import cv2

    n = len(crops)
    cols = int(np.ceil(np.sqrt(n)))
    rows = int(np.ceil(n / cols))
    h, w = crops[0].shape[:2]
    k = side / max(h, w)
    th, tw = max(1, round(h * k)), max(1, round(w * k))
    out = np.full((rows * (th + GAP) + GAP, cols * (tw + GAP) + GAP, 3), 255, np.uint8)
    for i, c in enumerate(crops):
        r, q = divmod(i, cols)
        y, x = GAP + r * (th + GAP), GAP + q * (tw + GAP)
        tile = cv2.resize(c[..., :3], (tw, th), interpolation=cv2.INTER_AREA)
        if guides:
            lines = tile.copy()
            for f in (0.25, 0.5, 0.75):
                cv2.line(lines, (0, round(th * f)), (tw, round(th * f)), (0, 220, 255), 1, cv2.LINE_AA)
                cv2.line(lines, (round(tw * f), 0), (round(tw * f), th), (0, 220, 255), 1, cv2.LINE_AA)
            tile = cv2.addWeighted(lines, 0.6, tile, 0.4, 0)
        out[y:y + th, x:x + tw] = tile
        if not numbered:
            continue
        text = str(i + 1)
        scale = 0.6
        (bw, bh), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
        cv2.rectangle(out, (x + 2, y + 2), (x + 8 + bw, y + 8 + bh), (255, 255, 255), -1)
        cv2.putText(out, text, (x + 5, y + 5 + bh), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 2, cv2.LINE_AA)
    return out
