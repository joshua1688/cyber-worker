"""滑块转的是一张图时（rotation registration）：认出「是同一张图在转」、滑一格转几度，再按图上线条算出四个横平竖直的方向。

- 在变的那一块（changing_area）：几张截图里变过的像素的外接框，中心就是转的中心。
- 两张差几度（turned）：把前一张按中心一度一度转着比，差得最少的角度；按离中心远近分几圈，每一圈在这个角度都
  远小于一般角度的差，才算整张一起转了（里外圈各转各的，总的差可能被大的那圈拉低，分圈才看得出）。
- 滑一格转几度（rate）：每张和第一张差的角度沿滑轨展开，过原点拟合一条直线；对不上直线、或者有几张不是纯转动，就不是转图。
- 四个方向（upright）：图上主要线条离横平竖直差几度（梯度方向的四倍角平均，doubled-angle 的推广），转回去再加 0 / 90 / 180 / 270。
不看内容、不认天地：哪一个才是「正」交给看图的模型挑。角度都按顺时针算（和网页 rotate(deg) 一个方向）。
"""
from __future__ import annotations

import math

import numpy as np

WORK = 128            # 量角度时那块画面缩到这么大（像素），快
CHANGED = 24          # 和第一张差这么多（0–255）算变过的像素
DISC = 0.42           # 只比中间这么大的一个圆（按半边长）：四个角转出去会露底
COARSE = 3            # 第一遍每几度比一次
PURE = 0.2            # 转过去最好的差 < 一般角度的差 × 这个：算纯转动（实测纯转 0.03–0.12，里外反着转 0.27 以上）
PURE_SHARE = 0.8      # 至少这么多张是纯转动
FIT = 6.0             # 各张角度离拟合直线的中位偏差（度）不超过这个
MIN_TURN = 20.0       # 整条滑轨至少转这么多度才算是转图
LINE_DISC = 0.40      # 量线条方向时只看中间这么大的圆
ZONES = 3             # 判断是不是整张一起转：从中心往外分成这么多圈，每圈都要对得上


def _disc(n: int, k: float) -> np.ndarray:
    yy, xx = np.mgrid[:n, :n]
    c = (n - 1) / 2
    return (xx - c) ** 2 + (yy - c) ** 2 <= (k * n) ** 2


def _gray(img: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.cvtColor(img[..., :3], cv2.COLOR_BGR2GRAY).astype(np.float32) if img.ndim == 3 else img.astype(np.float32)


def rotate(img: np.ndarray, deg: float) -> np.ndarray:
    """绕中心顺时针转 deg 度，大小不变，转出去的地方补边上的颜色。"""
    import cv2
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), -deg, 1.0)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def changing_area(crops: list[np.ndarray]) -> tuple[float, float, float] | None:
    """几张截图里在变的那一块：(中心 x, 中心 y, 半边长)，像素；没怎么变回 None。"""
    base = _gray(crops[0])
    moved = np.zeros(base.shape, bool)
    for c in crops[1:]:
        if c.shape[:2] == base.shape:
            moved |= np.abs(_gray(c) - base) > CHANGED
    ys, xs = np.nonzero(moved)
    if len(xs) < 50:
        return None
    x0, x1, y0, y1 = np.percentile(xs, 1), np.percentile(xs, 99), np.percentile(ys, 1), np.percentile(ys, 99)
    return (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0) / 2


def square(img: np.ndarray, area: tuple[float, float, float], side: int = WORK) -> np.ndarray:
    """以 area 为中心截一块正方形，缩到 side（越界的补边上的颜色）。"""
    import cv2
    cx, cy, r = area
    r = max(4.0, r)
    m = np.array([[1, 0, r - cx], [0, 1, r - cy]], np.float32)
    n = round(2 * r)
    out = cv2.warpAffine(img, m, (n, n), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return cv2.resize(out, (side, side), interpolation=cv2.INTER_AREA if n > side else cv2.INTER_CUBIC)


def shown(img: np.ndarray, area: tuple[float, float, float], deg: float, side: int) -> np.ndarray:
    """给模型看的一张：只把在变的那块（area 里的圆）绕它中心顺时针转 deg 度贴回原处，四周照原样，
    长边缩放到 side。只有里圈在转时，模型才看得到外圈、判断对没对上。"""
    import cv2
    cx, cy, r = area
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((cx, cy), -deg, 1.0)
    turned_img = cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    inside = np.zeros((h, w), np.uint8)
    cv2.circle(inside, (round(cx), round(cy)), round(r), 1, -1)
    out = img.copy()
    out[inside.astype(bool)] = turned_img[inside.astype(bool)]
    k = side / max(h, w)
    size = (max(1, round(w * k)), max(1, round(h * k)))
    return cv2.resize(out, size, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)


def turned(a: np.ndarray, b: np.ndarray) -> tuple[float, float, float]:
    """b 是 a 顺时针转了几度（0–360）、在这个角度各圈里差得最多的那圈的差、各角度总差的中位数。
    a、b 是 square() 出来的同样大小的块。"""
    ga, gb = _gray(a), _gray(b)
    n = ga.shape[0]
    mask = _disc(n, DISC)

    def err(t: float) -> float:
        return float(np.abs(rotate(ga, t) - gb)[mask].mean())

    errs = {float(t): err(t) for t in range(0, 360, COARSE)}
    best = min(errs, key=errs.__getitem__)
    for step in (1.0, 0.25):
        near = {best + d * step: err(best + d * step) for d in range(-COARSE, COARSE + 1)}
        errs.update(near)
        best = min(near, key=near.__getitem__)
    diff = np.abs(rotate(ga, best) - gb)
    yy, xx = np.mgrid[:n, :n]
    dist = np.hypot(xx - (n - 1) / 2, yy - (n - 1) / 2) / (DISC * n)
    worst = max(float(diff[(dist >= i / ZONES) & (dist < (i + 1) / ZONES)].mean()) for i in range(ZONES))
    return best % 360, worst, float(np.median(list(errs.values())))


def rate(crops: list[np.ndarray], spots: list[float]) -> tuple[float, tuple[float, float, float]] | None:
    """滑块在滑轨上每走 1（整条）图顺时针转几度（往回转是负的），和转的那一块；不是同一张图在转回 None。"""
    area = changing_area(crops)
    if area is None:
        return None
    blocks = [square(c, area) for c in crops]
    angles, pure = [0.0], 0
    for b in blocks[1:]:
        deg, best, typical = turned(blocks[0], b)
        pure += best < typical * PURE
        step = ((deg - angles[-1]) + 180) % 360 - 180  # 沿滑轨展开：相邻两张差不会超过半圈
        angles.append(angles[-1] + step)
    if pure < PURE_SHARE * (len(blocks) - 1):
        return None
    p, th = np.asarray(spots[:len(angles)], float), np.asarray(angles)
    if float(p @ p) <= 0:
        return None
    k = float(p @ th / (p @ p))
    if abs(k * p.max()) < MIN_TURN or float(np.median(np.abs(th - k * p))) > FIT:
        return None
    return k, area


def line_angle(block: np.ndarray) -> float:
    """主要线条离横平竖直差几度（-45 到 45）：再逆时针转这么多，线条就横平竖直。"""
    import cv2
    g = cv2.GaussianBlur(_gray(block), (3, 3), 0)
    gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mask = _disc(g.shape[0], LINE_DISC)
    mag, th = np.hypot(gx, gy)[mask], np.arctan2(gy, gx)[mask]
    z = (mag * np.exp(4j * th)).sum() / max(float(mag.sum()), 1e-6)
    phi = math.degrees(float(np.angle(z))) / 4
    return ((phi + 45) % 90) - 45


def upright(block: np.ndarray) -> list[float]:
    """把这一块顺时针再转多少度，线条横平竖直：四个（相差 90°），转得最少的在前。"""
    phi = line_angle(block)
    return sorted(((-phi + 90 * k) % 360 for k in range(4)), key=lambda a: min(a, 360 - a))


def place(turn: float, per: float, top: float) -> float | None:
    """要比第一张（滑轨 0 处）再顺时针转 turn 度，滑块停在滑轨哪里（0–top）；够不着回 None。"""
    if not per:
        return None
    period = 360 / abs(per)
    p = (turn / per) % period
    while p <= top + 1e-9:
        if p >= -1e-9:
            return min(max(p, 0.0), top)
        p += period
    return None
