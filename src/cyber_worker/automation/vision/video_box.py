"""竖屏页面里正在放的视频在哪一块：只看画面，不认应用（视频应用、网页里的播放器都一样）。

页面里的视频是一条横着的画面，左右几乎顶到边，上下两边贴着它的是页面的底色（一行里大部分是同一个颜色）。
找不到、有好几块分不清时给 None，不猜。
"""
from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np

Box = tuple[float, float, float, float]  # 左、上、宽、高，占整幅画面的比例

WIDE = 270  # 缩到这么宽再看：够准，也快（几毫秒）
NEAR = 7  # 颜色差这么多以内算同一个底色（0–255）；底色是画出来的，只有压缩带来的一点差
PLAIN = 0.72  # 一行里这么多是底色才算页面的底（弹幕、小按钮会占掉一些）
FILLED = 0.6  # 画面里贴着边界的那一行，这么多列不是底色
SIDE = 0.06  # 看左右贴边没有：两边各取这么宽
REACH = 0.5  # 两边这么多行不是底色才算贴到边（聊天文字、列表右边是空的）
BLANK = 0.12  # 中间最多有这么多行是底色：再多就是文字、列表，不是画面
CLEAN = 0.95  # 上下底色不一样时（网页：上面黑的标题栏、下面白的正文），那两行得干净到这个份上
ASPECTS = (1.2, 2.7)  # 宽 ÷ 高：竖的视频不用转方向
MARGIN = 0.06  # 左右最多各空这么多
BARS = 0.7  # 全屏以后两边的黑边（底色边）要有这么多是同一个颜色


def _off(row: np.ndarray, ground: np.ndarray) -> float:
    """这一片里不是底色的占多少。"""
    return float((np.abs(row - ground).max(axis=-1) > NEAR).mean())


def find_video(rgb: np.ndarray, near: Sequence[float] | None = None) -> Box | None:
    """rgb = 竖着的整屏画面；near = 刚点的地方（比例），有好几块时用来挑。"""
    h0, w0 = rgb.shape[:2]
    if w0 >= h0:
        return None
    h = round(h0 * WIDE / w0)
    img = cv2.resize(rgb, (WIDE, h), interpolation=cv2.INTER_AREA).astype(np.int16)
    ground = np.median(img, axis=1)
    share = (np.abs(img - ground[:, None]).max(axis=2) <= NEAR).mean(axis=1)
    plain = share >= PLAIN
    # 缩小时交界那一行是混色，隔一行比
    tops = [y for y in range(2, h - 3) if plain[y - 1] and plain[y - 2] and _off(img[y + 1], ground[y - 1]) >= FILLED]
    ends = [y for y in range(3, h - 2) if plain[y] and plain[y + 1] and _off(img[y - 2], ground[y]) >= FILLED]
    side = max(2, round(SIDE * WIDE))
    found: list[tuple[int, int]] = []
    for top in tops:
        for end in ends:
            if not ASPECTS[0] <= WIDE / max(1, end - top) <= ASPECTS[1]:
                continue
            alike = np.abs(ground[top - 1] - ground[end]).max() <= NEAR * 2
            if plain[top:end].mean() > BLANK or not (alike or min(share[top - 1], share[end]) >= CLEAN):
                continue
            block = img[top + 1:end - 1]
            if all(_off(s, ground[y]) >= REACH for s in (block[:, :side], block[:, -side:]) for y in (top - 1, end)):
                found.append((top, end))
    if not found:
        return None
    # 同一块会配出好几对（视频自己带的黑条、混色的那一行）：两边底色一样的先要，再要大的
    same = [f for f in found if np.abs(ground[f[0] - 1] - ground[f[1]]).max() <= NEAR]
    found = sorted(same or found, key=lambda f: f[0] - f[1])
    blocks: list[tuple[int, int]] = []
    for top, end in found:
        if all(end <= a or top >= b for a, b in blocks):
            blocks.append((top, end))
    if len(blocks) > 1:
        if near is None:
            return None
        blocks.sort(key=lambda b: abs((b[0] + b[1]) / 2 / h - near[1]))
    top, end = blocks[0]
    left, right = _sides(img[top:end])
    if left > MARGIN * WIDE or right < WIDE * (1 - MARGIN):
        return None
    y1, y2 = _exact(rgb, top * h0 / h, ground[top - 1], 1), _exact(rgb, end * h0 / h, ground[end], -1)
    return (left / WIDE, y1 / h0, (right - left) / WIDE, (y2 - y1) / h0)


def _exact(rgb: np.ndarray, about: float, ground: np.ndarray, inward: int) -> int:
    """回原图里找交界在哪一行：从外面往里走，第一行大半不是底色的。"""
    h, w = rgb.shape[:2]
    reach = max(3, round(2.5 * w / WIDE))
    for step in range(-reach, reach + 1):
        y = round(about) + step * inward + (0 if inward > 0 else -1)
        if 0 <= y < h and _off(rgb[y].astype(np.int16), ground) >= FILLED:
            return y if inward > 0 else y + 1
    return round(about)


def _sides(block: np.ndarray) -> tuple[int, int]:
    """这一条里画面左右到哪：两边一整列都是同一个颜色的是页面留的边。"""
    flat = (np.abs(block - np.median(block, axis=0)[None]).max(axis=2) <= NEAR).mean(axis=0) > 0.97
    left, right = 0, block.shape[1]
    while left < right and flat[left]:
        left += 1
    while right > left and flat[right - 1]:
        right -= 1
    return left, right


def fitted(aspect: float, screen: float) -> Box:
    """宽高比 aspect 的视频在宽高比 screen 的屏幕里放到最大、居中时占哪一块。"""
    w, h = min(1.0, aspect / screen), min(1.0, screen / aspect)
    return ((1 - w) / 2, (1 - h) / 2, w, h)


def fills(rgb: np.ndarray, aspect: float) -> bool:
    """横着的画面里，视频是不是正好按这个宽高比居中放着：它外面该是一整片底色。几乎占满时没有外面可看，算是。"""
    h, w = rgb.shape[:2]
    x, _y, bw, _bh = fitted(aspect, w / h)
    if bw > 0.97:
        return True
    small = cv2.resize(rgb, (WIDE, max(8, round(h * WIDE / w))), interpolation=cv2.INTER_AREA).astype(np.int16)
    edge = int(x * WIDE) - 1
    sides = (small[:, :edge], small[:, WIDE - edge:])
    return all(s.size and (np.abs(s - np.median(s, axis=(0, 1))).max(axis=2) <= NEAR * 2).mean() >= BARS for s in sides)


def ground_beside(rgb: np.ndarray, box: Box) -> tuple[int, int, int]:
    """视频旁边的底色：上面有空就看上面那一行，没有就看左边那一条。"""
    h, w = rgb.shape[:2]
    top, left = round(box[1] * h) - 3, round(box[0] * w) - 3
    part = rgb[top] if top >= 0 else rgb[:, :left].reshape(-1, 3) if left > 0 else np.zeros((1, 3))
    r, g, b = np.median(part, axis=0)
    return int(r), int(g), int(b)
