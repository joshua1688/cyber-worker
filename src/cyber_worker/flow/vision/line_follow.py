"""沿线找路（line following / minimal path tracing）：画面上有一条要描的线（虚线、实线、弯的、折的），
给起点和终点，找出一路贴着这条线的点。

画面上像线的东西很多（图片的边框、照片里的货架边、别的线），光看「像不像线」分不出要描的是哪一条，
所以先认这一条线的样子（seeded appearance model），再在它上面找最短路：
1. 只看路标围起来的那一块（ROI），窗口别处的线不掺和，缩小后线也更清楚。
2. 脊线图（ridge / vesselness，Frangi 一类的多尺度 Hessian 滤波）：细长的线响应大、团块响应小；
   尺度取起点终点附近响应最强的那个（一条线粗细一样）。
3. 线的样子：起点、终点就在线上，在它们外面一圈里，脊线强的像素算线上、弱的算线旁边，各数一遍颜色
   （颜色直方图），某种颜色在线上比在旁边常见多少，全图就按它打分（histogram back-projection 的比值）；
   像线又是这条线的颜色 = 线上。一条线可以有几种颜色（白芯加黑描边、虚线的空隙），亮的暗的都一样，
   照片背景、别的颜色的线就不算了。
4. 灰度闭运算把虚线的空隙接上（morphological closing），一整条线连起来，最短路不会改走连贯的边框。
5. 最短路（Dijkstra）：线上的像素便宜、线外贵，从起点走到终点就是一路贴着线。
   描一圈（起点 → 对面 → 起点）时，后一段走过前一段的地方要多花钱，不走回头路。

坐标都是图上的像素；图太大先缩小再找，找完放回原来的大小。
"""

from __future__ import annotations

import heapq
import math
from itertools import pairwise

import numpy as np

Point = tuple[float, float]

MAX_SIDE = 640  # 找路时那一块的长边缩到这么多像素：线要留几个像素宽才认得出颜色（400 时窗口里的细线只剩 2 像素）
DOT_PX = 7.0  # 给了起点终点多大时，按点的大小缩放：缩小后点的半径至少这么多像素（线和点画得一样粗细，线就不会细到认不出）
MAX_SIDE_CAP = 1200  # 按点缩放时长边最多这么多像素（找路的时间随面积涨）
SCALES = (1.0, 1.5, 2.5, 4.0, 6.0)  # 脊线的几个尺度（高斯 sigma，按缩小后的像素）：细线到粗线
OFF_LINE = 60.0  # 完全不在线上的像素比线上的贵这么多倍：绕线走的路比抄近路长几倍也照样沿线
SNAP = 0.04  # 给的点不在线上时，在这么大一圈里（长边的比例）挪到最近的线上
SNAP_AT = 0.5  # 脊线强度到这么多算「在线上」，挪点时用
ON_LINE = 0.3  # 找出的路上强度到这么多的点算贴着线，用来说找得准不准
REUSE = 30.0  # 描一圈时，后一段走到前一段走过的地方要多花这么多倍
REUSE_RADIUS = 0.03  # 前一段两边多宽算走过（长边的比例）
SIMPLIFY = 0.8  # 化简路线时允许偏离多少像素（缩小后的图上）
ROI_MARGIN = 1.0  # 找线的那一块：路标围起来的范围再往外扩这么多（按路标跨度）：弯得和两头一样远的线（深 V、U 形）也在里面
ROI_MIN = 0.15  # 路标挨得很近时那一块至少这么大（原图长边的比例）
DOT = 0.015  # 没说起点终点多大时，按这么大的点算（缩小后长边的比例）
RING = (1.3, 3.0)  # 在起点终点外面这一圈里取线的样子（按点的半径）
SEED_MIN = 4  # 一圈里线上、线旁边各至少取到这么多像素才算认出了线的颜色
SEED_TOP = 70  # 圈里脊线最强的这些（百分位以上）算线上的像素
BESIDE = 50  # 圈里脊线最弱的这些（百分位以下）算线旁边的像素
ALONG = 0.5  # 说找得准不准时：路的方向和线的方向差到这么多（横过线方向的 cos）以内才算顺着线走
COLOUR_BINS = 16  # 数颜色时 B、G、R 各分这么多档（12–24 档结果一样）
GAP = 0.02  # 闭运算接虚线空隙：核多大（缩小后长边的比例）
BRIDGE = 0.6  # 接上的空隙算多像线（1 = 和线上一样）
SAME_SPOT = 2.5  # 描一圈时各个路标都在起点这么近以内（按点的半径）：等于只给了起点，程序自己找圈上最远的一点当中途
POLARITY = False  # 按起点那段线分亮线 / 暗线（实验中：真截图的 W 更准，合成图变差，先关）
# 离线的正中（一阶导数过零处）多远还算在线上，按 sigma 的倍数（实验中：0.5 时真截图的 W 更准、合成图变差，先放宽到等于不用）
CENTRE = 100.0


def ridge_layers(img: np.ndarray) -> list[np.ndarray]:
    """每个尺度一层细长线条的强度（没归一化），带正负：正 = 比两边亮的线，负 = 比两边暗的线。
    Hessian 看横过线弯得厉害、顺着线不弯（团块压低）；再照 Steger 的线检测，只认线的正中：
    横过线方向的一阶导数在这一点附近过零（亮度坡的半腰，也就是色块边、图片边框旁边，不算线）。"""
    import cv2

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray.astype(np.float32) / 255.0
    layers = []
    for sigma in SCALES:
        g = cv2.GaussianBlur(gray, (0, 0), sigma)
        dx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3) / 8
        dy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3) / 8
        dxx = cv2.Sobel(g, cv2.CV_32F, 2, 0, ksize=3) / 4
        dyy = cv2.Sobel(g, cv2.CV_32F, 0, 2, ksize=3) / 4
        dxy = cv2.Sobel(g, cv2.CV_32F, 1, 1, ksize=3) / 4
        # Hessian 的两个特征值：横过线的方向弯得厉害（|l1| 大），顺着线几乎不弯（|l2| 小）
        half = (dxx + dyy) / 2
        root = np.sqrt(((dxx - dyy) / 2) ** 2 + dxy ** 2)
        a, b = half + root, half - root
        big = np.abs(a) >= np.abs(b)
        l1, l2 = np.where(big, a, b), np.where(big, b, a)
        strength = np.abs(l1) * sigma ** 2  # 乘 sigma² 让各个尺度能比
        blobness = np.abs(l2) / (np.abs(l1) + 1e-9)  # 团块两个方向都弯：不像线
        # 横过线的方向 n（l1 的特征向量），线的正中离这里多远：t = -(∇g·n) / l1（Steger）
        nx, ny = dxy, l1 - dxx
        flat = np.hypot(nx, ny) < 1e-9
        nx, ny = np.where(flat, l1 - dyy, nx), np.where(flat, dxy, ny)
        norm = np.hypot(nx, ny) + 1e-9
        t = -(dx * nx + dy * ny) / norm / (l1 + np.where(l1 >= 0, 1e-9, -1e-9))
        centre = np.exp(-0.5 * (t / (CENTRE * sigma)) ** 2)
        layers.append(-np.sign(l1) * strength * np.exp(-(blobness ** 2) / (2 * 0.5 ** 2)) * centre)
    return layers


def _normalise(layer: np.ndarray) -> np.ndarray:
    top = float(np.percentile(layer, 99)) or 1.0
    return np.clip(layer / top, 0.0, 1.0)


def ridge_map(img: np.ndarray, near: list[tuple[int, int]] | None = None, radius: int = 0,
              radii: list[float] | None = None) -> np.ndarray:
    """细长线条的强度图（0–1）。给了 near（线上的几个点）：一条线粗细一样、亮暗也一样，只用在这些点附近
    响应最强的那个尺度和亮暗（比它细的字、比它粗的色块边、亮暗相反的线就不算了）；没给就取各尺度里最大的。
    给了 radii（起点终点是多大的色点）：只看点外面那一圈（线从点里出来的地方），点本身的边不算。"""
    layers = ridge_layers(img)
    if not near:
        return _normalise(np.maximum.reduce([np.abs(x) for x in layers]))
    h, w = layers[0].shape
    yy, xx = np.ogrid[:h, :w]
    masks = []
    for i, (x, y) in enumerate(near):
        d2 = (xx - x) ** 2 + (yy - y) ** 2
        if radii:
            r = radii[i]
            masks.append((d2 >= (r * RING[0]) ** 2) & (d2 <= max(r * RING[1], r + 3) ** 2))
        else:
            masks.append(d2 <= radius * radius)

    def around(layer: np.ndarray) -> float:
        return float(np.mean([layer[m].max() if m.any() else 0.0 for m in masks]))

    options = [np.clip(sign * layer, 0, None) for layer in layers for sign in (1, -1)] if POLARITY else \
        [np.abs(layer) for layer in layers]
    scores = [around(_normalise(x)) for x in options]
    return _normalise(options[int(np.argmax(scores))])


def _snap(ridge: np.ndarray, p: tuple[int, int], radius: int) -> tuple[int, int]:
    """点不在线上：挪到一圈以内最近的线上；附近没有线就不动。"""
    x, y = p
    h, w = ridge.shape
    if ridge[y, x] >= SNAP_AT:
        return p
    x0, x1, y0, y1 = max(0, x - radius), min(w, x + radius + 1), max(0, y - radius), min(h, y + radius + 1)
    ys, xs = np.nonzero(ridge[y0:y1, x0:x1] >= SNAP_AT)
    if not len(xs):
        return p
    d = (xs + x0 - x) ** 2 + (ys + y0 - y) ** 2
    i = int(np.argmin(d))
    if d[i] > radius * radius:
        return p
    return int(xs[i] + x0), int(ys[i] + y0)


_STEPS = [(dx, dy, math.hypot(dx, dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]


def shortest_path(cost: np.ndarray, start: tuple[int, int], end: tuple[int, int]) -> list[tuple[int, int]]:
    """8 邻接的 Dijkstra：走一步的花费 = 两头像素花费的平均 × 步长。"""
    h, w = cost.shape
    flat = cost.ravel().tolist()
    dist = [math.inf] * (h * w)
    back = [-1] * (h * w)
    s, t = start[1] * w + start[0], end[1] * w + end[0]
    dist[s] = 0.0
    todo = [(0.0, s)]
    while todo:
        d, i = heapq.heappop(todo)
        if i == t:
            break
        if d > dist[i]:
            continue
        y, x = divmod(i, w)
        ci = flat[i]
        for dx, dy, step in _STEPS:
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h:
                j = ny * w + nx
                nd = d + (ci + flat[j]) * 0.5 * step
                if nd < dist[j]:
                    dist[j] = nd
                    back[j] = i
                    heapq.heappush(todo, (nd, j))
    path, i = [], t
    while i != -1:
        path.append((i % w, i // w))
        if i == s:
            break
        i = back[i]
    return path[::-1]


def _farthest_on_line(line: np.ndarray, start: tuple[int, int]) -> tuple[int, int] | None:
    """和起点连着的那条线上离起点最远的一点（描一圈时当中途：去那里再从另一边回来）。没有连着的线回 None。"""
    import cv2
    mask = (line >= SNAP_AT).astype(np.uint8)
    n, labels = cv2.connectedComponents(mask, connectivity=8)
    x, y = start
    if n < 2 or not labels[y, x]:
        return None
    ys, xs = np.nonzero(labels == labels[y, x])
    i = int(np.argmax((xs - x) ** 2 + (ys - y) ** 2))
    if math.hypot(xs[i] - x, ys[i] - y) < 3:
        return None
    return int(xs[i]), int(ys[i])


def _roi(img: np.ndarray, waypoints: list[Point]) -> tuple[int, int, int, int]:
    """路标围起来的那一块往外扩：(x0, y0, x1, y1)。"""
    h, w = img.shape[:2]
    xs, ys = [p[0] for p in waypoints], [p[1] for p in waypoints]
    span = max(max(xs) - min(xs), max(ys) - min(ys), ROI_MIN * max(h, w))
    m = span * ROI_MARGIN
    return (max(0, int(min(xs) - m)), max(0, int(min(ys) - m)),
            min(w, int(max(xs) + m) + 1), min(h, int(max(ys) + m) + 1))


def _rings(shape: tuple[int, int], pts: list[tuple[int, int]], radii: list[float]) -> np.ndarray:
    """起点终点外面那一圈（线从点里出来的地方），点本身的边不算。"""
    h, w = shape
    yy, xx = np.ogrid[:h, :w]
    ring = np.zeros((h, w), bool)
    for (x, y), r in zip(pts, radii, strict=True):
        d2 = (xx - x) ** 2 + (yy - y) ** 2
        ring |= (d2 >= (r * RING[0]) ** 2) & (d2 <= max(r * RING[1], r + 3) ** 2)
    return ring


def colour_likeness(img: np.ndarray, ridge: np.ndarray, ring: np.ndarray) -> np.ndarray | None:
    """每个像素的颜色有多像这条线（0–1）：圈里线上的颜色直方图和线旁边的比（颜色在线上比在旁边常见多少）。
    圈里像素太少、分不出线上线旁边就是 None。"""
    vals = ridge[ring]
    if vals.size < 2 * SEED_MIN:
        return None
    on = ring & (ridge >= max(float(np.percentile(vals, SEED_TOP)), ON_LINE))
    off = ring & (ridge <= float(np.percentile(vals, BESIDE)))
    if on.sum() < SEED_MIN or off.sum() < SEED_MIN:
        return None
    q = img.astype(np.int32) * COLOUR_BINS // 256
    idx = (q[..., 0] * COLOUR_BINS + q[..., 1]) * COLOUR_BINS + q[..., 2]
    n = COLOUR_BINS ** 3
    line = np.bincount(idx[on], minlength=n).astype(np.float32)
    beside = np.bincount(idx[off], minlength=n).astype(np.float32)
    line /= line.sum()
    beside /= beside.sum()
    return (line / (line + beside + 1.0 / n))[idx]


def line_map(small: np.ndarray, pts: list[tuple[int, int]], radii: list[float]) -> tuple[np.ndarray, np.ndarray]:
    """这一条线在哪（0–1）：像线 × 是这条线的颜色，再把虚线的空隙接上。认不出颜色就只看像不像线。
    返回 (接上空隙的，没接的)：找路用前一个，说找得准不准用后一个（接上的空隙不算真看到了线）。"""
    import cv2

    side = max(small.shape[:2])
    ridge = ridge_map(small, pts, max(2, round(SNAP * side)), radii)
    like = colour_likeness(small, ridge, _rings(ridge.shape, pts, radii)) if small.ndim == 3 else None
    line = ridge * like if like is not None else ridge
    seen = _normalise(line.astype(np.float32))
    k = max(3, round(GAP * side)) | 1
    closed = cv2.morphologyEx(seen, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    # 接上的只算半个线：虚线的空隙走得过去，尖角里面填上的那块却比沿着线拐过去贵，不抄近路
    line = np.maximum(seen, BRIDGE * closed)
    for (x, y), r in zip(pts, radii, strict=True):  # 起点终点本身（一个色点）也算线上：从点里出发走出来
        cv2.circle(line, (x, y), max(1, round(r)), 1.0, -1)
        cv2.circle(seen, (x, y), max(1, round(r)), 1.0, -1)
    return line, seen


def support(seen: np.ndarray, route: list[tuple[int, int]]) -> float:
    """路上有多少比例真贴着这条线：离路一个虚线空隙以内看得到线（没接空隙的图），而且那里的线顺着路的方向
    （结构张量看那一小块线条朝哪）。路标给错、直接连过去、横穿别的线都会低；顺着另一条差不多的线走看不出来。"""
    import cv2

    if len(route) < 2:
        return 0.0
    k = max(3, round(GAP * max(seen.shape))) | 1
    near = cv2.dilate((seen >= ON_LINE).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    smooth = cv2.GaussianBlur(seen, (0, 0), 1.0)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
    jxx, jyy, jxy = (cv2.GaussianBlur(v, (0, 0), k / 2) for v in (gx * gx, gy * gy, gx * gy))
    normal = 0.5 * np.arctan2(2 * jxy, jxx - jyy)  # 横过线的方向（亮度变得最快的方向）
    pts = np.array(route, np.float32)
    reach = max(2, k // 2)
    idx = np.arange(len(pts))
    xs, ys = pts[:, 0].astype(int), pts[:, 1].astype(int)
    nx, ny = np.cos(normal[ys, xs]), np.sin(normal[ys, xs])

    def along(other: np.ndarray) -> np.ndarray:
        d = other - pts
        across = np.abs(nx * d[:, 0] + ny * d[:, 1]) / (np.hypot(d[:, 0], d[:, 1]) + 1e-9)
        return across < ALONG

    # 往前、往后看一段，有一边顺着线就算（拐角上两边方向不一样）
    ok = along(pts[np.minimum(idx + reach, len(pts) - 1)]) | along(pts[np.maximum(idx - reach, 0)])
    return float(np.mean((near[ys, xs] > 0) & ok))


def follow(img: np.ndarray, waypoints: list[Point], close: bool = False,
           radii: list[float] | None = None) -> tuple[list[Point], float]:
    """沿着画面上的线，从第一个点依次走过每个点（close：最后回到第一个点）。radii：每个点（起点的色点）多大，像素。
    返回 (一路的点（原图像素），路上有多少比例贴着线)。"""
    import cv2

    if len(waypoints) < 2 and not (close and waypoints):
        return list(waypoints), 0.0
    near = SAME_SPOT * (max(radii) if radii else DOT * max(img.shape[:2]))
    ring = close and all(math.dist(p, waypoints[0]) <= near for p in waypoints)
    if ring:  # 描一圈只给了起点（起点终点是同一个点）：整张图里找这一圈，路上的中途程序自己找
        waypoints, radii = waypoints[:1], radii[:1] if radii else radii
        x0, y0, x1, y1 = 0, 0, img.shape[1], img.shape[0]
    else:
        x0, y0, x1, y1 = _roi(img, waypoints)
    img = img[y0:y1, x0:x1]
    waypoints = [(x - x0, y - y0) for x, y in waypoints]
    h, w = img.shape[:2]
    k = min(1.0, MAX_SIDE / max(h, w))
    if radii and len(radii) == len(waypoints):  # 小点细线（窗口里的验证框）：别缩得太小，按点的大小留够像素
        k = min(1.0, max(k, DOT_PX / float(np.median(radii))), MAX_SIDE_CAP / max(h, w))
    small = cv2.resize(img, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA) if k < 1 else img
    sh, sw = small.shape[:2]
    side = max(sh, sw)
    radius = max(2, round(SNAP * side))
    pts = [(min(max(round(x * k), 0), sw - 1), min(max(round(y * k), 0), sh - 1)) for x, y in waypoints]
    sizes = [r * k for r in radii] if radii and len(radii) == len(pts) else [DOT * side] * len(pts)
    ridge, seen = line_map(small, pts, sizes)
    base = 1.0 + OFF_LINE * (1.0 - ridge) ** 2
    pts = [_snap(ridge, p, radius) for p in pts]
    if ring and (far := _farthest_on_line(ridge, pts[0])) is not None:
        pts.append(far)
    if close:
        pts.append(pts[0])
    walked = np.zeros((sh, sw), np.uint8)
    route: list[tuple[int, int]] = []
    keep_clear = max(2, round(REUSE_RADIUS * side))
    for a, b in pairwise(pts):
        cost = base
        if route:  # 不走回头路：前面走过的地方贵，但两头的点附近放开（一圈要从前一段旁边回到起点）
            used = walked.copy()
            for p in (a, b):
                cv2.circle(used, p, keep_clear * 2, 0, -1)
            cost = base * np.where(used > 0, REUSE, 1.0)
        leg = shortest_path(cost.astype(np.float64), a, b)
        cv2.polylines(walked, [np.array(leg, np.int32)], False, 1, thickness=keep_clear * 2 + 1)
        route.extend(leg if not route else leg[1:])
    on = support(seen, route)
    simple = cv2.approxPolyDP(np.array(route, np.float32).reshape(-1, 1, 2), SIMPLIFY, False).reshape(-1, 2).tolist()
    if tuple(simple[-1]) != route[-1]:  # 首尾是同一点（描一圈）时化简会丢掉最后一点：补回来
        simple.append(list(route[-1]))
    return [(float(x) / k + x0, float(y) / k + y0) for x, y in simple], on
