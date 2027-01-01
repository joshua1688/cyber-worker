"""在画面上找二维码（QR code detection）：只找位置，不解码；登录码中间常有图标，解码常失败，找位置不受影响。"""
from __future__ import annotations

import numpy as np

PAD = 0.08       # 框往外扩这么多（按边长），带上码周围的白边（静区），手机才扫得出来
MIN_SIDE = 60    # 比这小的不算（多半是图标里的花纹）
SQUARE = 1.25  # 长边比短边长过这么多就不是二维码
FINDER_MIN = 7  # 定位图形至少这么大（像素）：一个模块 1 像素的码已经扫不出了
FINDERS_MAX = 120  # 最多看这么多个定位图形（字多的网页上「回」字之类也会混进来）
SQUARE_FILL = 0.82  # 填满外接矩形这么多算方的（圆的约 0.785）
ROUND_FILL = 0.8  # 填满外接圆这么多算圆的
ROUND_REACH = 1.4  # 小程序码半径 / 圆心到眼睛的距离（实测约 1.35，往外放一点）
DARK_LOW, DARK_HIGH = 0.2, 0.75  # 码里深色占的比例
FLIPS_MIN = 8  # 码里每行至少这么多次深浅交替
SAME_BOX = 0.6  # 两个框重叠这么多算同一张码
SAME = 18.0      # 两张码缩成同样大小后，平均每个像素差不到这么多就算同一张


def find(img: np.ndarray) -> tuple[int, int, int, int] | None:
    """画面里最大的一个二维码的框（像素：左、上、右、下，已带白边）；没有回 None。"""
    got = find_all(img)
    return got[0] if got else None


def find_all(img: np.ndarray) -> list[tuple[int, int, int, int]]:
    """画面里所有登录码的框（已带白边），大的在前；登录页上常同时有「下载 App」之类的码。
    先按定位图形找（二维码三个角的「回」字块，微信小程序码三个角的同心圆眼睛），再用 OpenCV 的检测器补。"""
    import cv2
    gray = cv2.cvtColor(img[:, :, :3], cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    H, W = gray.shape[:2]
    found = [*_by_finders(gray), *_by_detector(gray)]
    out: list[tuple[float, tuple[int, int, int, int]]] = []
    for x0, y0, x1, y1 in found:
        side = float(min(x1 - x0, y1 - y0))
        if side < MIN_SIDE or max(x1 - x0, y1 - y0) > side * SQUARE:  # 码是方的（小程序码外框也是方的）：长条是误认
            continue
        box = (max(0, int(x0 - side * PAD)), max(0, int(y0 - side * PAD)),
               min(W, int(x1 + side * PAD)), min(H, int(y1 + side * PAD)))
        if not any(_overlap(box, b) > SAME_BOX for _, b in out):
            out.append((side, box))
    out.sort(key=lambda t: -t[0])
    return [b for _, b in out]


def _by_detector(gray: np.ndarray) -> list[tuple[float, float, float, float]]:
    import cv2
    for det in (cv2.QRCodeDetectorAruco(), cv2.QRCodeDetector()):
        try:
            ok, pts = det.detectMulti(gray)
        except cv2.error:
            ok, pts = False, None
        if ok and pts is not None:
            return [(*p.reshape(-1, 2).min(axis=0), *p.reshape(-1, 2).max(axis=0)) for p in pts]
    return []


def _finders(gray: np.ndarray) -> list[tuple[float, float, float, str]]:
    """定位图形（finder pattern）：三层嵌套的轮廓（外框、空一圈、中间实心）。
    方的（填满外接矩形）是二维码的；圆的（填满外接圆、不填满矩形）是小程序码的眼睛。回 (中心 x, y, 边长, 种类)。"""
    import cv2
    out = []
    for binary in _binaries(gray):
        contours, tree = cv2.findContours(binary, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
        if tree is None:
            continue
        tree = tree[0]
        for i, c in enumerate(contours):
            hole = tree[i][2]
            if hole < 0 or tree[hole][2] < 0:
                continue
            core = tree[hole][2]
            outer, inner = cv2.contourArea(c), cv2.contourArea(contours[core])
            _, _, w, h = cv2.boundingRect(c)
            if outer < FINDER_MIN ** 2 or inner <= 0 or not 0.8 < w / h < 1.25:
                continue
            (cx, cy), r = cv2.minEnclosingCircle(c)
            in_box, in_circle, ratio = outer / (w * h), outer / (np.pi * r * r), outer / inner
            ix, iy, iw, ih = cv2.boundingRect(contours[core])
            if abs(ix + iw / 2 - cx) > w * 0.15 or abs(iy + ih / 2 - cy) > h * 0.15:  # 三层不同心
                continue
            if in_box >= SQUARE_FILL and 3 <= ratio <= 9:
                out.append((cx, cy, (w + h) / 2, "square"))
            elif in_circle >= ROUND_FILL and in_box < SQUARE_FILL and 3 <= ratio <= 60:
                out.append((cx, cy, (w + h) / 2, "round"))
    return out


def _binaries(gray: np.ndarray) -> list[np.ndarray]:
    """深色的码和浅色的码（暗色网页上反色的）各一张黑白图：深的地方是 255。"""
    import cv2
    dark = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 51, 10)
    light = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 51, -10)
    return [dark, light]


def _by_finders(gray: np.ndarray) -> list[tuple[float, float, float, float]]:
    """三个一样大、同种的定位图形摆成等腰直角（转过的也认）：框出整张码。
    先配边短的（挨在一起的几张码，定位块不会被拼到别的码上），框里不像码（黑白比例、黑白交替）的不要。"""
    marks = _finders(gray)[:FINDERS_MAX]
    found = []
    for a in range(len(marks)):
        for b in range(len(marks)):
            for c in range(b + 1, len(marks)):
                if a in (b, c):
                    continue
                A, B, C = marks[a], marks[b], marks[c]
                if not A[3] == B[3] == C[3] or max(A[2], B[2], C[2]) > min(A[2], B[2], C[2]) * 1.3:
                    continue
                ab, ac = np.hypot(B[0] - A[0], B[1] - A[1]), np.hypot(C[0] - A[0], C[1] - A[1])
                bc = np.hypot(C[0] - B[0], C[1] - B[1])
                low, high = (1.8, 26) if A[3] == "square" else (3, 40)
                if (max(ab, ac) > min(ab, ac) * 1.15 or abs(bc / np.hypot(ab, ac) - 1) > 0.08
                        or not low * A[2] <= min(ab, ac) <= high * A[2]):
                    continue
                found.append((max(ab, ac), (a, b, c)))
    boxes = []
    used: set[int] = set()
    for _, trio in sorted(found):
        if set(trio) & used:
            continue
        A, B, C = (marks[i] for i in trio)
        if A[3] == "square":  # 第四个角 = B + C - A；定位块中心离码边半个块
            xs = [A[0], B[0], C[0], B[0] + C[0] - A[0]]
            ys = [A[1], B[1], C[1], B[1] + C[1] - A[1]]
            half = A[2] / 2
            box = (min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half)
        else:  # 小程序码：圆心在斜边中点，半径约是圆心到眼睛的 ROUND_REACH 倍
            mx, my = (B[0] + C[0]) / 2, (B[1] + C[1]) / 2
            r = np.hypot(A[0] - mx, A[1] - my) * ROUND_REACH
            box = (mx - r, my - r, mx + r, my + r)
        if _looks_like_code(gray, box, A[3]):
            boxes.append(box)
            used |= set(trio)
    return boxes


def _looks_like_code(gray: np.ndarray, box: tuple[float, float, float, float], kind: str) -> bool:
    """框里像不像码：深色占一部分（不是一片白、一片黑），每行深浅交替很多次（模块一格一格的）。
    小程序码是圆的，只看中间那块方。"""
    import cv2
    x0, y0, x1, y1 = (round(float(v)) for v in box)
    if kind == "round":
        cut = (x1 - x0) * 0.15
        x0, y0, x1, y1 = int(x0 + cut), int(y0 + cut), int(x1 - cut), int(y1 - cut)
    part = gray[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
    if part.size == 0 or min(part.shape) < 8:
        return False
    _, ink = cv2.threshold(part, 0, 1, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    dark = float(ink.mean())
    flips = float(np.abs(np.diff(ink.astype(np.int8), axis=1)).sum(axis=1).mean())  # 每行平均交替次数
    return DARK_LOW <= dark <= DARK_HIGH and flips >= FLIPS_MIN


def looks_like_code(img: np.ndarray) -> bool:
    """一块截图像不像码（别处框来的，比如模型指的地方）：按黑白比例和深浅交替打分。"""
    import cv2
    gray = cv2.cvtColor(img[:, :, :3], cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    h, w = gray.shape[:2]
    return min(h, w) >= MIN_SIDE and _looks_like_code(gray, (0, 0, w, h), "square")


def _overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))


def same(a: np.ndarray, b: np.ndarray) -> bool:
    """两张截下来的码是不是同一张（换了一张新码、上面盖了「已扫描」都算不同）。"""
    import cv2
    if a.size == 0 or b.size == 0:
        return False
    small = [cv2.resize(cv2.cvtColor(x[:, :, :3], cv2.COLOR_BGR2GRAY), (64, 64), interpolation=cv2.INTER_AREA)
             for x in (a, b)]
    return float(np.abs(small[0].astype(np.int16) - small[1].astype(np.int16)).mean()) < SAME


def read(img: np.ndarray) -> list[str]:
    """画面上每个二维码里写的内容（网址、文字）；没有、读不出是空的。"""
    import cv2
    try:
        ok, texts, _, _ = cv2.QRCodeDetector().detectAndDecodeMulti(img)
    except (cv2.error, AttributeError):  # 安装包里的精简版没有这个模块
        return []
    return [t for t in texts if t] if ok else []


def readable(img: np.ndarray) -> bool:
    """这张码读得出内容（好码）；盖了字、变灰的过期码一般读不出。"""
    import cv2
    try:
        text, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
    except cv2.error:
        return False
    return bool(text)
