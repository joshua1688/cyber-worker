"""截图打码（redaction）。hide 只抹指定的几处；redact 整张抹，留下界面的样子（窗口、按钮、输入框、排版），
用在整个画面都是私人内容、或者没法判断哪些是隐私的时候。

整张抹：
- 认出的字：先用旁边的底色盖住，再画一条占位的横条，看得出这里有几行字、多长。
- 照片、头像、封面、二维码、壁纸：颜色杂的地方换成大范围的平均色，看不出是谁、是什么。不靠认脸。
- 很小的单色图标、通用按钮上的字（返回、搜索）留着：看得出停在哪个界面。
抹完由 redact 放大、拉开明暗各认一遍字（深色画面底部那种很淡的字，原样认不出，人还看得见），
还认得出的接着抹；抹不干净就报错，不给只抹了一半的。
"""
from __future__ import annotations

from collections.abc import Callable, Sequence

import cv2
import numpy as np

CELLS = 128  # 一行分成几格
BUSY = 3.5  # 一格里颜色起伏超过这么多：不是界面的纯色底
SPREAD = 11  # 照片取多大范围的平均色（格）
ICON = 3  # 图标最多占几格宽、几格高
COLOURFUL, COLOURED = 26, 0.06  # 小块里带颜色的像素超过这么多：是头像、角标，不是图标
GAP = 5  # 一块里隔着这么几格以内的空当也算照片：脸、天空自己是平的
PASSES = 3  # 抹完再查，最多几遍
HUGE = 0.25  # 查漏时认到的「字」高过画面这么多：是把大片底色看成了字，照着抹会把版面整块盖掉
SURE = 0.5  # 认字有这么大把握才算还认得出


class NotClean(ValueError):
    """查了几遍还有认得出的字。"""


def _box(b, w: int, h: int, grow: int = 2) -> tuple[int, int, int, int]:
    return (max(0, int(b.x) - grow), max(0, int(b.y) - grow),
            min(w, int(np.ceil(b.x + b.w)) + grow), min(h, int(np.ceil(b.y + b.h)) + grow))


def _wipe(img: np.ndarray, texts: Sequence) -> list[tuple[int, int, int, int, np.ndarray]]:
    """把字换成旁边的底色；返回每处的位置和占位条的颜色。"""
    h, w = img.shape[:2]
    bars, src = [], img.copy()
    for b in texts:
        x0, y0, x1, y1 = _box(b, w, h)
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        part = src[y0:y1, x0:x1]
        rim = np.concatenate([part[0], part[-1], part[:, 0], part[:, -1]])
        back = np.median(rim, axis=0)
        bars.append((x0, y0, x1, y1, back * 0.62 + part.reshape(-1, 3).mean(axis=0) * 0.38 + (12 if back.mean() < 128 else -12)))
        img[y0:y1, x0:x1] = back
    return bars


def _photos(img: np.ndarray) -> np.ndarray:
    """颜色杂的格子换成大范围的平均色；小的单色图标照原样。"""
    h, w = img.shape[:2]
    cell = max(4, round(w / CELLS))
    cols, rows = -(-w // cell), -(-h // cell)
    full = cv2.copyMakeBorder(img, 0, rows * cell - h, 0, cols * cell - w, cv2.BORDER_REPLICATE).astype(np.float32)

    def mean(x: np.ndarray) -> np.ndarray:
        return cv2.resize(x, (cols, rows), interpolation=cv2.INTER_AREA)

    small = mean(full)
    rough = np.sqrt(np.maximum(mean(full * full) - small * small, 0)).max(axis=2)
    tint = np.ptp(full, axis=2)
    busy = (rough > BUSY).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(busy, connectivity=8)
    big = np.zeros_like(busy)
    for i in range(1, n):
        x, y, cw, ch, _area = stats[i]
        inside = tint[y * cell:(y + ch) * cell, x * cell:(x + cw) * cell]
        if cw > ICON or ch > ICON or float((inside > COLOURFUL).mean()) > COLOURED:
            big[labels == i] = 1
    big = cv2.morphologyEx(big, cv2.MORPH_CLOSE, np.ones((GAP, GAP), np.uint8))
    weight = cv2.blur(big.astype(np.float32), (SPREAD, SPREAD), borderType=cv2.BORDER_CONSTANT)
    colour = cv2.blur(small * big[..., None], (SPREAD, SPREAD), borderType=cv2.BORDER_CONSTANT)
    flat = colour / np.maximum(weight, 1e-6)[..., None]
    up = cv2.resize(flat, (cols * cell, rows * cell), interpolation=cv2.INTER_NEAREST)[:h, :w]
    where = cv2.resize(big, (cols * cell, rows * cell), interpolation=cv2.INTER_NEAREST)[:h, :w]
    return np.where(where[..., None] > 0, up, img).astype(np.uint8)


def _apart(b, others: Sequence) -> bool:
    return all(b.x + b.w <= o.x or o.x + o.w <= b.x or b.y + b.h <= o.y or o.y + o.h <= b.y for o in others)


def cover(shot: np.ndarray, texts: Sequence = (), kept: Sequence = ()) -> np.ndarray:
    """shot：BGR。texts：要抹的字（有 x / y / w / h）；kept：照原样留着的字，和要抹的叠在一起就不留。"""
    img = (shot[:, :, :3] if shot.ndim == 3 else cv2.cvtColor(shot, cv2.COLOR_GRAY2BGR)).copy()
    bars = _wipe(img, texts)
    out = _photos(img)
    for x0, y0, x1, y1, colour in bars:
        inset = max(1, (y1 - y0) // 4)
        cv2.rectangle(out, (x0 + 1, y0 + inset), (max(x0 + 1, x1 - 2), max(y0 + inset, y1 - inset - 1)),
                      tuple(float(c) for c in np.clip(colour, 0, 255)), -1)
    for b in kept:
        if _apart(b, texts):
            x0, y0, x1, y1 = _box(b, img.shape[1], img.shape[0], grow=0)
            out[y0:y1, x0:x1] = (shot[:, :, :3] if shot.ndim == 3 else img)[y0:y1, x0:x1]
    return out


def hide(shot: np.ndarray, texts: Sequence, areas: Sequence[tuple[int, int, int, int]]) -> np.ndarray:
    """只抹这几处：字换成横条，areas（左、上、右、下）涂成一片平均色；别的原样。"""
    out = shot[:, :, :3].copy()
    for x0, y0, x1, y1 in areas:
        out[y0:y1, x0:x1] = out[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0)
    for x0, y0, x1, y1, colour in _wipe(out, texts):
        inset = max(1, (y1 - y0) // 4)
        cv2.rectangle(out, (x0 + 1, y0 + inset), (max(x0 + 1, x1 - 2), max(y0 + inset, y1 - inset - 1)),
                      tuple(float(c) for c in np.clip(colour, 0, 255)), -1)
    return out


def _lifted(img: np.ndarray) -> np.ndarray:
    """一小块一小块拉开明暗：很淡的字也显出来。"""
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    lab[:, :, 0] = cv2.createCLAHE(clipLimit=6.0, tileGridSize=(8, 8)).apply(lab[:, :, 0])
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def readable(img: np.ndarray, read: Callable[[np.ndarray], Sequence]) -> list:
    """放大一倍、拉开明暗再各认一遍：还认得出的字，位置换回原图。"""
    big = cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    found = [*read(big), *read(_lifted(big))]
    return [type(b)(b.text, b.x / 2, b.y / 2, b.w / 2, b.h / 2, b.score)
            for b in found if b.score >= SURE and b.h < big.shape[0] * HUGE and any(c.isalnum() for c in b.text)]


def redact(shot: np.ndarray, read: Callable[[np.ndarray], Sequence],
           keep: Callable[[str], bool] = lambda _: False) -> np.ndarray:
    """抹掉以后放大再查，查到的接着抹。read：认字；keep：哪些字不用抹。抹不干净抛 NotClean。"""
    found = [*read(shot)]
    kept = [b for b in found if b.score >= SURE and keep(b.text)]
    texts = [b for b in found if b not in kept]
    for _ in range(PASSES):
        out = cover(shot, texts, kept)
        left = [b for b in readable(out, read) if not keep(b.text)]
        if not left:
            return out
        texts += left
    raise NotClean("截图里还有抹不干净的字，这次先不带截图")
