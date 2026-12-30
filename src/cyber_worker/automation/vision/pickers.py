"""选择界面：每一项是哪一块、勾没勾（checkbox detection + lattice inference）。

选图、选文件、选人、选规格都长一个样：一组一样大、排得齐的小框（圆的、方的），每个框管旁边一块内容。
1. 小框：多档明暗下取轮廓，留下大小合适、像圆或圆角方的；空心的看有没有一圈线，勾上的看是不是一整块颜色
2. 排成行列：按最常见的间距排出格子；一列的（列表）每个框管自己那一行
3. 逐格看勾没勾；这一格有内容却看不清框，状态是 None（看不出），不当成没勾
只看样子，不分是哪个程序。截图约每点 1–3 像素，尺寸都按点算。
"""
from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass, replace

import cv2
import numpy as np

Box = tuple[float, float, float, float]  # x、y、宽、高（点）

HALF_MIN, HALF_MAX = 6.5, 16.0  # 小框的半边长 / 半径（点）
SAME_SIZE = 2.2     # 同一组的半径最多差这么多
ALIGNED = 3.5       # 同一行、同一列的中心最多差这么多
LINE_STEP = 12      # 框线和里外至少差这么多灰度
LINE_CLEAR = 0.88   # 框线清楚的方向占这么多：是一个框
LINE_FAINT = 0.5    # 已经知道这里该有框：这么多就算
FILL_FLAT = 28      # 勾上的框靠边一圈是同一个颜色：和中位数差不到这么多
FILL_SHARE = 0.8
FILL_APART = 36     # 和框外面差这么多
FILL_COLOUR = 90    # 有颜色：饱和度到这么多
INK_DARK, INK_LIGHT = 60, 225
STROKE = 70         # 对勾、圆点、数字和底色差这么多
CONTENT = 25        # 和页面底色差这么多：有内容
CELL_FULL = 0.3     # 一格里这么多是内容：这一格有东西
CELL_MIN = 48.0     # 一格至少这么宽
PAD_MAX = 26.0      # 网格离两边最多这么远
WIDE = 9            # 一行最多几格
ROW_MIN, ROW_MAX = 26.0, 170.0  # 列表一行的高度
LOOKS_OFF = 14      # 两个对勾缩成 12×12 平均差不到这么多
TALL_MIN, TALL_MAX = 0.55, 2.0  # 一格的高和宽
INSET_OFF = 5.0
MARKS_MAX = 150
LONE_CORNER = 0.32  # 只有一个框时：得在图的角上，离边不超过格子的这么多


@dataclass(frozen=True)
class Item:
    """一项：box 这一项的整块；mark 它的小框（圆心 x、y、半径），没找到是 None；ticked 勾没勾，看不出是 None。"""
    box: Box
    mark: tuple[float, float, float] | None
    ticked: bool | None
    row: int
    col: int


@dataclass(frozen=True)
class Picker:
    items: tuple[Item, ...] = ()
    grid: bool = False  # 一格格的（选图）；False 是一行行的（选文件、选人）


@dataclass(frozen=True)
class _Mark:
    x: float  # 像素
    y: float
    r: float
    square: bool
    ticked: bool


class _Shot:
    """一张截图和它的几种底图，免得反复转。"""

    def __init__(self, shot: np.ndarray, scale: float) -> None:
        self.k = scale
        self.colour = shot[:, :, :3].astype(int)
        self.gray8 = cv2.cvtColor(shot[:, :, :3], cv2.COLOR_BGR2GRAY)
        self.gray = self.gray8.astype(int)
        self.sat8 = cv2.cvtColor(shot[:, :, :3], cv2.COLOR_BGR2HSV)[:, :, 1]
        small = cv2.resize(shot[:, :, :3], None, fx=1 / scale, fy=1 / scale, interpolation=cv2.INTER_AREA).astype(int)
        self.height, self.width = small.shape[:2]
        codes = small // 4 @ np.array([4096, 64, 1])  # 每色分 64 档，最多的那种颜色是页面底色
        top = int(np.bincount(codes.ravel()).argmax())
        ground = np.array([top // 4096, top // 64 % 64, top % 64]) * 4 + 2
        self.content = (np.abs(small - ground).max(axis=2) > CONTENT).astype(np.uint8)

    def full(self, box: Box) -> float:
        x, y, w, h = box
        part = self.content[max(0, int(y) + 2):int(y + h) - 2, max(0, int(x) + 2):int(x + w) - 2]
        return float(part.mean()) if part.size else 0.0


def _rim(x: float, y: float, r: float, square: bool) -> tuple[np.ndarray, np.ndarray]:
    """框线上均匀的 64 个点：圆，或者圆角方。"""
    a = np.linspace(0, 2 * np.pi, 64, endpoint=False)
    c, s = np.cos(a), np.sin(a)
    if square:  # 超椭圆：四条边直、四个角圆
        stretch = 1 / (np.abs(c) ** 6 + np.abs(s) ** 6) ** (1 / 6)
        c, s = c * stretch, s * stretch
    return x + r * c, y + r * s


def _at(img: np.ndarray, x: float, y: float, r: float, square: bool) -> np.ndarray:
    xs, ys = _rim(x, y, r, square)
    return img[np.clip(ys.round().astype(int), 0, img.shape[0] - 1), np.clip(xs.round().astype(int), 0, img.shape[1] - 1)]


def _outline(s: _Shot, x: float, y: float, r: float, square: bool, slack: float = 1.5) -> tuple[float, float]:
    """这里有没有一圈框线：（比里外都亮或都暗的方向占多少, 线在多大的半径上）。"""
    best = (0.0, r)
    for d in np.arange(-slack * s.k, slack * s.k + 0.1, 0.5):
        line, inner, outer = (_at(s.gray, x, y, r + d + e * s.k, square) for e in (0.0, -2.2, 2.2))
        share = max(float(np.mean(line - np.maximum(inner, outer) >= LINE_STEP)),
                    float(np.mean(np.minimum(inner, outer) - line >= LINE_STEP)))
        best = max(best, (share, r + d))
    return best


def _filled(s: _Shot, x: float, y: float, r: float, square: bool) -> bool:
    """框里是一整块颜色、上面有对勾 / 数字，或者空心框里有个圆点：勾上了。"""
    rims = np.concatenate([_at(s.colour, x, y, r * f, square) for f in (0.7, 0.78)])  # 避开框线和里面的圆点
    paint = np.median(rims, axis=0)
    flat = float(np.mean(np.abs(rims - paint).max(axis=1) <= FILL_FLAT)) >= FILL_SHARE
    outside = _at(s.colour, x, y, r + 3.5 * s.k, square)
    apart = float(np.mean(np.abs(outside - paint).max(axis=1) >= FILL_APART)) >= 0.6
    a, b = int(max(0, y - r)), int(max(0, x - r))
    part = s.colour[a:int(y + r) + 1, b:int(x + r) + 1]
    yy, xx = np.mgrid[a:a + part.shape[0], b:b + part.shape[1]]
    middle = part[np.maximum(np.abs(xx - x), np.abs(yy - y)) <= 0.62 * r]
    calm = float(outside.std(axis=0).max()) < LINE_STEP
    if calm and len(middle) and _outline(s, x, y, r, square)[0] >= LINE_CLEAR:
        # 平整底色上的空心框：里面还是这个底色，画了圆点、对勾就是选上了（圆点不一定在正中）
        off = np.abs(middle - np.median(outside, axis=0)).max(axis=1) >= STROKE * 0.6
        if 0.08 <= float(np.mean(off)) <= 0.9:
            return True
    if not flat or not len(middle):
        return False
    strokes = float(np.mean(np.abs(middle - paint).max(axis=1) >= STROKE))
    if apart:
        # 边是齐的：颜色在边线上一下子就变；照片里慢慢过渡的一团颜色不算
        edges = [np.abs(_at(s.colour, x, y, r + d * s.k, square) - paint).max(axis=1) >= FILL_APART for d in (0.5, 1.5)]
        if max(float(np.mean(e)) for e in edges) < 0.8:
            return False
        vivid = float(np.median(_at(s.sat8.astype(int), x, y, r * 0.82, square))) >= FILL_COLOUR
        ink = paint.max() <= INK_DARK or paint.min() >= INK_LIGHT  # 黑白灰的：得是很深或很浅的一块，半透明的底不算
        return ((vivid or ink) and 0.05 <= strokes <= 0.7) or (vivid and strokes < 0.05)
    # 框里和框外一个底色：里面有圆点、对勾才是选上了；叠在花的图上的不算
    return calm and strokes >= 0.06


def _blank(s: _Shot, x: float, y: float, r: float, square: bool) -> bool:
    """没勾的实心框：里面一整块浅色或灰色、什么都没画，和外面分得开（没有框线，或者框线和照片一样暗）。"""
    a, b = int(max(0, y - 0.7 * r)), int(max(0, x - 0.7 * r))
    middle = s.colour[a:int(y + 0.7 * r) + 1, b:int(x + 0.7 * r) + 1].reshape(-1, 3)
    if not len(middle):
        return False
    paint = np.median(middle, axis=0)
    if float(np.mean(np.abs(middle - paint).max(axis=1) <= FILL_FLAT)) < 0.98 or paint.max() - paint.min() > FILL_FLAT:
        return False
    return any(float(np.mean(np.abs(_at(s.colour, x, y, r + d * s.k, square) - paint).max(axis=1) >= FILL_APART)) >= 0.9
               for d in (1.0, 2.0, 3.5))


def _shapes(s: _Shot) -> list[tuple[float, float, float, bool]]:
    """大小合适、像圆或圆角方的轮廓：（中心 x、y、半径，是不是方的）。"""
    lo, hi = 2 * (HALF_MIN - 1) * s.k, 2 * (HALF_MAX + 1) * s.k
    seen: dict[tuple[int, int, int], tuple[float, float, float, bool]] = {}
    masks = [s.gray8 >= t for t in (40, 70, 100, 130, 160, 190, 215, 235, 248)]
    masks += [s.sat8 >= t for t in (90, 140)]
    masks.append(cv2.dilate(cv2.Canny(s.gray8, 60, 140), np.ones((2, 2), np.uint8)) > 0)
    for mask in masks:
        contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            x, y, w, h = cv2.boundingRect(c)
            if not (lo <= w <= hi and lo <= h <= hi and 0.84 <= w / h <= 1.19):
                continue
            share = cv2.contourArea(cv2.convexHull(c)) / (w * h)
            if share < 0.7 or cv2.contourArea(c) < 0.8 * share * w * h:
                continue
            found = (x + (w - 1) / 2, y + (h - 1) / 2, (w + h) / 4, share > 0.87)
            seen.setdefault((round(found[0] / 3), round(found[1] / 3), round(found[2] / 2)), found)
    return list(seen.values())


def _marks(s: _Shot) -> list[_Mark]:
    out: list[tuple[float, _Mark]] = []
    for x, y, r, square in _shapes(s):
        line, at = _outline(s, x, y, r, square)
        ticked = _filled(s, x, y, at if line >= LINE_CLEAR else r, square)
        if line >= LINE_CLEAR or ticked or _blank(s, x, y, r, square):
            out.append((r, _Mark(x, y, at if line >= LINE_CLEAR else r, square, ticked)))
    kept: list[_Mark] = []
    for _, m in sorted(out, key=lambda it: -it[0]):  # 同一处认出几个：留最外面的（里面那个是圆点、对勾）
        if all(abs(m.x - o.x) > o.r or abs(m.y - o.y) > o.r for o in kept):
            kept.append(m)
    return kept


def _lines(values: Sequence[float]) -> list[float]:
    """差不多一样的并成一条（行、列的位置）。"""
    groups: list[list[float]] = []
    for v in sorted(values):
        if groups and v - groups[-1][-1] <= ALIGNED:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [float(np.median(g)) for g in groups]


def _pitch(lines: Sequence[float], least: float) -> float:
    """行、列的间距：每一段都是它的整数倍（中间可能缺一个）；排不齐是 0。"""
    gaps = [b - a for a, b in itertools.pairwise(lines)]
    if not gaps:
        return 0.0
    step = min(gaps)
    if step < least or any(abs(g / step - round(g / step)) * step > ALIGNED for g in gaps):
        return 0.0
    return float((lines[-1] - lines[0]) / sum(round(g / step) for g in gaps))


def _agree(s: _Shot, marks: Sequence[_Mark]) -> list[_Mark]:
    """勾上的都是同一个颜色：和多数不一样、又看得见框线的，是图里碰巧像。"""
    ticked = [m for m in marks if m.ticked]
    paints = {id(m): np.median(_at(s.colour, m.x, m.y, 0.75 * m.r, m.square), axis=0) for m in ticked}

    def same(m: _Mark) -> int:
        return sum(np.abs(paints[id(m)] - v).max() <= FILL_APART for v in paints.values())
    most = max(map(same, ticked), default=0)
    odd = {id(m) for m in ticked if same(m) < most and _outline(s, m.x, m.y, m.r, m.square)[0] >= LINE_FAINT}
    return [replace(m, ticked=False) if id(m) in odd else m for m in marks]


def _groups(s: _Shot, marks: Sequence[_Mark]) -> list[list[_Mark]]:
    """一样形状、一样大的归一组，多的在前。勾上的和没勾的常差一条边线，形状也容易看混，都宽一点。"""
    out: list[list[_Mark]] = []
    for seed in marks:
        near = [m for m in marks if abs(m.r - seed.r) <= SAME_SIZE * s.k and (m.square == seed.square or m.ticked != seed.ticked)]
        if near not in out:
            out.append(near)
    return sorted(out, key=lambda g: (sum(not m.ticked for m in g) > 0, len(g)), reverse=True)  # 个个都勾着的先放一放


def _state(s: _Shot, x: float, y: float, r: float, square: bool) -> tuple[bool | None, float, float]:
    """该有框的地方：（勾没勾，看不出是 None；框的准确中心）。"""
    best = (0.0, x, y)
    for dx in (0.0, -1.5, 1.5, -3.0, 3.0):
        for dy in (0.0, -1.5, 1.5, -3.0, 3.0):
            cx, cy = x + dx * s.k, y + dy * s.k
            if _filled(s, cx, cy, r, square):
                line, _ = _outline(s, cx, cy, r, square)
                if line < LINE_CLEAR or _filled(s, cx, cy, r * 0.9, square):
                    return True, cx, cy
            clear = 1.0 if _blank(s, cx, cy, r, square) else _outline(s, cx, cy, r, square, 1.0)[0]
            best = max(best, (clear, cx, cy))
    return (False if best[0] >= LINE_FAINT else None), best[1], best[2]


def _block(s: _Shot, marks: Sequence[_Mark]) -> Box | None:
    """框叠在上面的那片内容（一张图，或者几张图连成的一片）的外框；框在页面底色上时是 None。"""
    solid = cv2.morphologyEx(s.content, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(solid)
    hit: list[int] = []
    for m in marks:
        x, y, r = m.x / s.k, m.y / s.k, m.r / s.k
        around = labels[max(0, int(y - r - 5)):int(y + r + 6), max(0, int(x - r - 5)):int(x + r + 6)]
        ids = np.bincount(around.ravel(), minlength=n)
        ids[0] = 0
        top = int(ids.argmax())
        if ids[top] and min(stats[top][2], stats[top][3]) >= CELL_MIN * 0.8:
            hit.append(top)
    if len(hit) * 2 <= len(marks):
        return None
    boxes = [stats[i] for i in set(hit)]
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes)
    return float(x0), float(y0), float(x1 - x0), float(y1 - y0)


def _tops_below(s: _Shot, lefts: Sequence[float], across: float, after: float) -> list[float]:
    """下面还有哪几排图：左边对着某一列、差不多一格宽的内容，各自的上沿。"""
    solid = cv2.morphologyEx(s.content, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(solid)
    found = [float(y) for x, y, w, h, _ in stats[1:]
             if y >= after - ALIGNED and h >= 0.5 * across and w >= 0.8 * across and any(abs(x - v) <= ALIGNED for v in lefts)]
    return _lines(found)


def _grid(s: _Shot, marks: Sequence[_Mark]) -> Picker | None:
    """叠在图上的框：排出一格格。"""
    block = _block(s, marks)
    if block is None:
        return None
    bx, by, bw, bh = block
    xs, ys = _lines([m.x / s.k for m in marks]), _lines([m.y / s.k for m in marks])
    across = _pitch(xs, CELL_MIN)
    down = _pitch(ys, CELL_MIN)
    if (len(xs) > 1 and not across) or (len(ys) > 1 and not down):
        return None
    if not across:  # 只有一列：格子和行距一样宽，或者就是那一张图
        side = down or min(bw, bh)
        across = side if bw > 1.3 * side else bw
    if not down:
        down = across if bh > 1.3 * across or abs(bh - across) <= 0.15 * across else bh
    left, top = bx + ((xs[0] - bx) // across) * across, by + ((ys[0] - by) // down) * down
    dx, dy = xs[0] - left, ys[0] - top
    cols = round((s.width - bx) / across + 0.2)
    if across < CELL_MIN or down < CELL_MIN or not 1 <= cols <= WIDE or bx > PAD_MAX + across * (cols > 1):
        return None
    left = xs[0] - dx - across * int((xs[0] - dx - bx + ALIGNED) // across)
    if len(marks) < 4 and not (min(dx, across - dx) <= LONE_CORNER * across and min(dy, down - dy) <= LONE_CORNER * down):
        return None
    if len(marks) < 4 and (not TALL_MIN <= down / across <= TALL_MAX or by + bh > top + (ys[-1] - ys[0]) + 1.3 * down):
        return None  # 框只有上面一排、下面连着一整页：是状态栏、标题栏上的图标
    if _icons(s, marks, grid=True):
        return None
    if len(marks) == 1 and abs(min(dx, across - dx) - min(dy, down - dy)) > INSET_OFF:  # 角上的框离两条边一样远
        return None
    if len(marks) == 1 and (abs(across - down) > 0.12 * across or abs(s.width / across - round(s.width / across)) > 0.12):
        return None  # 单独一个框：得是正好排满一行的方格，不然多半是图上的一个按钮
    r = float(np.median([m.r for m in marks]))
    square = sum(m.square for m in marks) * 2 > len(marks)
    items, matched = [], 0
    tops = [top + i * down for i in range(int((s.height - top) // down) + 1)]
    if len(ys) == 1:  # 只有一排有框，不知道行距（图下面常有一段字）：下面几排从图的上沿认
        tops = [top, *_tops_below(s, [left + c * across for c in range(cols)], across, top + down)]
    for row, y in enumerate(tops):
        for col in range(cols):
            box = (left + col * across, y, across, down)
            cx, cy = box[0] + dx, box[1] + dy
            if cx + r / s.k > s.width + 1 or cy + r / s.k > s.height or box[1] + down > s.height + ALIGNED:
                continue
            mine = next((m for m in marks if abs(m.x / s.k - cx) <= ALIGNED and abs(m.y / s.k - cy) <= ALIGNED), None)
            if mine is not None:
                matched += 1
                items.append(Item(box, (mine.x / s.k, mine.y / s.k, mine.r / s.k), mine.ticked, row + 1, col + 1))
            elif s.full(box) >= CELL_FULL:
                told, px, py = _state(s, cx * s.k, cy * s.k, r, square)
                at = None if told is None else (px / s.k, py / s.k, r / s.k)
                items.append(Item(box, at, told, row + 1, col + 1))
    if matched < 0.7 * len(marks) or sum(i.mark is not None for i in items) * 2 < len(items):
        return None
    return Picker(tuple(items), True)


def _icons(s: _Shot, marks: Sequence[_Mark], grid: bool = False) -> bool:
    """一列都像勾上了的：每个的底色、里面画的不一样，是菜单的图标，不是勾选框。"""
    ticked = [m for m in marks if m.ticked]
    if len(ticked) < 2:
        return False
    looks = []
    for m in ticked:
        x0, y0, x1, y1 = (int(v) for v in (m.x - 0.7 * m.r, m.y - 0.7 * m.r, m.x + 0.7 * m.r, m.y + 0.7 * m.r))
        looks.append(cv2.resize(s.colour[max(0, y0):y1 + 1, max(0, x0):x1 + 1].astype(np.uint8), (12, 12),
                                interpolation=cv2.INTER_AREA).astype(int))
    paints = np.array([np.median(look.reshape(-1, 3), axis=0) for look in looks])
    if (paints.max(axis=0) - paints.min(axis=0)).max() > FILL_APART:
        return True
    return not grid and len(ticked) == len(marks) and max(float(np.abs(look - looks[0]).mean()) for look in looks[1:]) > LOOKS_OFF


def _list(s: _Shot, marks: Sequence[_Mark]) -> Picker | None:
    """在页面底色上、排成一列的框：每个管自己那一行。"""
    ys = _lines([m.y / s.k for m in marks])
    if len(ys) != len(marks) or len(marks) < 2 or _icons(s, marks):
        return None
    gaps = np.diff(ys)
    if gaps.min() < ROW_MIN or gaps.max() > 3 * ROW_MAX or np.median(gaps) > ROW_MAX:
        return None
    r = float(np.median([m.r for m in marks])) / s.k
    x = float(np.median([m.x for m in marks])) / s.k
    if len(marks) < 4 and not (min(x, s.width - x) <= 0.2 * s.width):  # 两三个小框：在一行的头上或尾上才像勾选
        return None
    step = float(gaps.min())
    items = []
    for i, m in enumerate(sorted(marks, key=lambda m: m.y)):
        y = m.y / s.k
        half = [min(step, ys[j] - ys[j - 1]) / 2 for j in (i, i + 1) if 0 < j < len(ys)]
        items.append(Item((0.0, y - half[0], float(s.width), half[0] + half[-1]), (m.x / s.k, y, r), m.ticked, i + 1, 1))
    return Picker(tuple(items), False)


def _aligned(s: _Shot, marks: Sequence[_Mark]) -> list[_Mark]:
    """里面最多的、能排成行列的那些：标题栏的小图标、照片里碰巧像框的不算。"""
    best: list[_Mark] = []

    def on(v: float, base: float, step: float) -> bool:
        return abs((v - base) - round((v - base) / step) * step) <= ALIGNED * s.k if step else abs(v - base) <= ALIGNED * s.k

    for a in marks:
        across = {0.0} | {b.x - a.x for b in marks if abs(b.y - a.y) <= ALIGNED * s.k and b.x - a.x >= CELL_MIN * s.k}
        for dx in across:
            column = [m for m in marks if on(m.x, a.x, dx)]
            down = {0.0} | {b.y - a.y for b in column if abs(b.x - a.x) <= ALIGNED * s.k and b.y - a.y >= CELL_MIN * s.k}
            for dy in down:
                got = [m for m in column if on(m.y, a.y, dy)]
                if len(got) > len(best):
                    best = got
    return best


def find(shot: np.ndarray, scale: float) -> Picker:
    """这个画面是不是选择界面：每一项是哪一块、勾没勾；不是就是空的。"""
    s = _Shot(shot, scale)
    marks = _marks(s)
    if len(marks) > MARKS_MAX:  # 到处都像框：是花纹、棋盘、满屏的图标
        return Picker()
    groups = _groups(s, marks)
    for group in (_agree(s, g) for g in groups):
        on_pictures = [m for m in group if _block(s, [m]) is not None]
        for some in (group, _aligned(s, on_pictures)):
            if some and (grid := _grid(s, some)) is not None:
                return grid
        for x in _lines([m.x / s.k for m in group]):
            column = [m for m in group if abs(m.x / s.k - x) <= ALIGNED]
            if _block(s, column) is None and (rows := _list(s, column)) is not None:
                return rows
    lone = [grid for m in marks if (grid := _grid(s, [m])) is not None]
    return lone[0] if len(lone) == 1 else Picker()
