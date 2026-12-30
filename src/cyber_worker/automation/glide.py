"""光标游过去的路线和快慢（直播小窗、真实执行共用一份）。

规则（和用户一起定的，设计图 screenshots/2026-11-12-cursor 第 13–26 轮）：
- 任何地方都不能有尖角：转弯半径 ≥ max(这段的最小半径, 速度² / A_LAT)，速度越快弯越宽；
  最小半径远的是 R_MIN，近的按距离等比例缩小（radius_for：小步不兜大圈，弯和距离始终成比例）；
- 近的路段（< 150 点，到 300 点慢慢放开）不走 S 形；不出边界（离边至少 MARGIN）；
- 一步一步走：从一个点出发时沿用游过来的方向（不原地拧头），只挑到达方向和两头弯的力度，
  让整段弯得最少、不绕远；知道再下一个点时（连着做）往后多看一步；
- 实在挑不出来（很近又要掉头）：先一整段圆弧 / 两段同方向的圆弧，再不行才「弧 + 直线 + 弧」；
- 快慢按路线定：每一处按弯的急缓限速，前后加减速有上限——进弯前先减速，弯里慢慢过，出了弯再加速；
  长距离有最快速度。

单位：点（屏幕点 / 页面像素），时间：秒。只依赖 numpy。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

R_MIN = 36.0  # 最小转弯半径（远的路段）
R_RATIO = 0.4  # 近的路段按距离缩小：半径 ≤ 距离 × 它（两张牌隔 30 点，弯大约 12 点），弯和距离始终成比例
R_FLOOR = 6.0  # 再近也不小于它
MARGIN = 16.0  # 离边界至少这么远
A_LAT = 4700.0  # 挑路线时：横向加速度上限（快的地方弯要更宽）
V_MAX = 650.0  # 最快速度
A_TURN = 2400.0  # 定速度时：弯里的横向加速度上限
A_LONG = 1100.0  # 定速度时：前后方向的加减速上限
SAMPLES = 200  # 最终路线的分段数
DETOUR = 10.0  # 多绕路的扣分：越大越不爱兜大圈
CHECK_SLACK = 1.2  # 挑路线时每段只取 100 个点量弯：最急的一下可能夹在两个点中间，要求的半径多留两成
TAU = math.pi * 2

Point = tuple[float, float]
Bounds = tuple[float, float, float, float]  # x0, y0, x1, y1


@dataclass
class Glide:
    points: np.ndarray  # (N, 2)
    times: np.ndarray  # (N,) 从出发算起的秒数，最后一个 = 用时
    heading: float  # 到达时的方向（弧度，屏幕坐标：y 向下）

    @property
    def duration(self) -> float:
        return float(self.times[-1])

    def at(self, t: float) -> Point:
        """t 秒时在哪。"""
        if t <= 0:
            return float(self.points[0][0]), float(self.points[0][1])
        if t >= self.duration:
            return float(self.points[-1][0]), float(self.points[-1][1])
        k = int(np.searchsorted(self.times, t))
        t0, t1 = self.times[k - 1], self.times[k]
        r = (t - t0) / ((t1 - t0) or 1)
        p = self.points[k - 1] + (self.points[k] - self.points[k - 1]) * r
        return float(p[0]), float(p[1])

    def scaled(self, duration: float) -> Glide:
        """整体拉长 / 压短到给定用时（快慢的样子不变）。"""
        k = duration / self.duration if self.duration > 0 else 0.0
        return Glide(self.points, self.times * k, self.heading)

    def keyframes(self, n: int = 48) -> list[tuple[float, float, float]]:
        """按时间均匀取 n+1 个 (x, y, t)，给页面 / 画特效的子进程用。"""
        if self.duration <= 0:
            x, y = self.points[-1]
            return [(float(x), float(y), 0.0)]
        out = []
        for i in range(n + 1):
            t = self.duration * i / n
            x, y = self.at(t)
            out.append((x, y, t))
        return out


def travel_time(chord: float, length: float) -> float:
    """挑路线时估的用时：Fitts 定律（越远越久但越来越缓）+ 最快速度。"""
    return max(0.52 + 0.12 * math.log2(chord / 20 + 1), 2.2 * length / V_MAX)


def _bezier(p0, c1, c2, p1, u):
    """u: (M,) → (..., M, 2)，控制点可以带前置维度。"""
    v = 1 - u
    b0, b1, b2, b3 = v ** 3, 3 * v * v * u, 3 * v * u * u, u ** 3
    return (b0[:, None] * p0[..., None, :] + b1[:, None] * c1[..., None, :]
            + b2[:, None] * c2[..., None, :] + b3[:, None] * p1[..., None, :])


def _metrics(pts, chord, bounds, need_r):
    """一批曲线的打分：弯曲总量 E、长度、是否出界、是否比要求的半径急、S 形程度。pts: (..., M+1, 2)。"""
    v = np.diff(pts, axis=-2)
    dl = np.linalg.norm(v, axis=-1)
    length = dl.sum(-1)
    x0, y0, x1, y1 = bounds
    inner = pts[..., 1:, :]
    out = ((inner[..., 0] < x0 + MARGIN) | (inner[..., 0] > x1 - MARGIN)
           | (inner[..., 1] < y0 + MARGIN) | (inner[..., 1] > y1 - MARGIN)).any(-1)
    a, b = v[..., :-1, :], v[..., 1:, :]
    f = np.arctan2(a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0], (a * b).sum(-1))
    ds = np.maximum((dl[..., :-1] + dl[..., 1:]) / 2, 1e-6)
    energy = (f * f / ds).sum(-1)
    with np.errstate(divide="ignore"):
        rk = np.where(np.abs(f) > 1e-9, ds / np.abs(f), np.inf)
    viol = (rk < need_r).any(-1) | (dl < 1e-6).any(-1)
    sway = np.minimum(np.clip(f, 0, None).sum(-1), np.clip(-f, 0, None).sum(-1))
    return energy, length, out, viol, sway


def radius_for(chord: float) -> float:
    """这一段的最小转弯半径：远的 R_MIN，近的按距离等比例缩小（小步不兜大圈）。"""
    return min(R_MIN, max(R_FLOOR, R_RATIO * chord))


def _need_radius(chord: float, m: int) -> np.ndarray:
    """这一段每处要求的最小转弯半径：按估的速度（最小加加速度的速度曲线），半径 ≥ v² / A_LAT。"""
    vavg = chord / travel_time(chord, chord)
    u = (np.arange(2, m + 1) - 0.5) / m
    v = vavg * 30 * u * u * (1 - u) * (1 - u)
    return np.maximum(radius_for(chord), v * v / A_LAT) * CHECK_SLACK


def _no_s(chord, sway):
    """近的路段不走 S：150 点以内不准，到 300 点慢慢放开。"""
    w = min(1.0, max(0.0, (300 - chord) / 150))
    pen = np.where(sway > 0.3, 1000.0 if w >= 1 else 3 * w * sway, 0.0)
    return pen


def _score(p0, p1, a0, ends, h0s, h1s, m, bounds):
    """从 p0（方向 a0）到 p1：所有 到达方向 × 出发力度 × 到达力度 的组合一起算。返回 cost (A, H0, H1)。"""
    chord = max(1.0, math.dist(p0, p1))
    ca = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
    p0a, p1a = np.asarray(p0, float), np.asarray(p1, float)
    c1 = p0a + np.stack([np.cos(a0) * h0s, np.sin(a0) * h0s], -1)  # (H0, 2)
    dirs = np.stack([np.cos(ends), np.sin(ends)], -1)  # (A, 2)
    c2 = p1a - dirs[:, None, :] * h1s[None, :, None]  # (A, H1, 2)
    u = np.linspace(0, 1, m + 1)
    # (A, H0, H1, M+1, 2)
    pts = _bezier(p0a[None, None, None, :], c1[None, :, None, :], c2[:, None, :, :], p1a[None, None, None, :], u)
    energy, length, out, viol, sway = _metrics(pts, chord, bounds, _need_radius(chord, m))
    bad = viol | out
    return (energy + DETOUR * (length - chord) / chord ** 2 + 1.2 / chord * (1 - np.cos(ends - ca))[:, None, None]
            + np.where(bad, 1000.0, 0.0) + _no_s(chord, sway))


def _arc_to(p0, th0, p1, n):
    """从 p0 沿 th0 出发、正好经过 p1 的一整段圆弧。返回 (点列, 半径, 到达方向) 或 None。"""
    tx, ty = math.cos(th0), math.sin(th0)
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    cr = tx * dy - ty * dx
    if abs(cr) < 1e-6:
        return None
    sg = 1.0 if cr > 0 else -1.0
    r = (dx * dx + dy * dy) / (2 * abs(cr))
    c = (p0[0] - ty * r * sg, p0[1] + tx * r * sg)
    f0, f1 = math.atan2(p0[1] - c[1], p0[0] - c[0]), math.atan2(p1[1] - c[1], p1[0] - c[0])
    df = f1 - f0
    if sg > 0:
        while df <= 0:
            df += TAU
    else:
        while df >= 0:
            df -= TAU
    f = f0 + df * np.linspace(0, 1, n + 1)
    return np.stack([c[0] + np.cos(f) * r, c[1] + np.sin(f) * r], -1), r, th0 + df


def _inside(pts, bounds) -> bool:
    x0, y0, x1, y1 = bounds
    return bool(((pts[:, 0] >= x0 + MARGIN) & (pts[:, 0] <= x1 - MARGIN)
                 & (pts[:, 1] >= y0 + MARGIN) & (pts[:, 1] <= y1 - MARGIN)).all())


def _same_turn(p0, th0, p1, bounds, r_min=R_MIN):
    """一路往同一边转的两段圆弧（第一段转 0 度时就是一整段圆弧）：没有直线、不拐 S。"""
    best = None
    for sg in (1.0, -1.0):
        for k in (1, 1.3, 1.7, 2.2, 3, 4, 5.5, 7.5, 10):
            r1 = k * r_min
            nx, ny = -math.sin(th0) * sg, math.cos(th0) * sg
            c1 = (p0[0] + nx * r1, p0[1] + ny * r1)
            a0 = math.atan2(p0[1] - c1[1], p0[0] - c1[0])
            for j in range(72):
                phi = j / 72 * TAU
                a = a0 + sg * phi * np.linspace(0, 1, 401)
                first = np.stack([c1[0] + np.cos(a) * r1, c1[1] + np.sin(a) * r1], -1)
                h = th0 + sg * phi
                arc = _arc_to(tuple(first[-1]), h, p1, 400)
                if arc is None:
                    continue
                pts2, r2, end = arc
                if r2 < r_min or (end - h) * sg <= 0:
                    continue
                length = r1 * phi + r2 * abs(end - h)
                if best is not None and length >= best[0]:
                    continue
                pts = np.concatenate([first, pts2[1:]])
                if _inside(pts, bounds):
                    best = (length, pts, end)
    return None if best is None else (best[1], best[2])


def _dubins(p0, th0, p1, th1, r, n, only=None):
    """最小转弯半径为 r 的「圆弧 + 直线 + 圆弧」等六种走法里最短的那条（Dubins）。"""
    md = lambda x: x % TAU  # noqa: E731
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    d = math.hypot(dx, dy) / r
    th = math.atan2(dy, dx)
    al, be = md(th0 - th), md(th1 - th)
    sa, sb, ca, cb, cab = math.sin(al), math.sin(be), math.cos(al), math.cos(be), math.cos(al - be)
    words = []
    p2 = 2 + d * d - 2 * cab + 2 * d * (sa - sb)
    if p2 >= 0:
        t1 = math.atan2(cb - ca, d + sa - sb)
        words.append(("LSL", md(-al + t1), math.sqrt(p2), md(be - t1)))
    p2 = 2 + d * d - 2 * cab + 2 * d * (sb - sa)
    if p2 >= 0:
        t1 = math.atan2(ca - cb, d - sa + sb)
        words.append(("RSR", md(al - t1), math.sqrt(p2), md(-be + t1)))
    p2 = -2 + d * d + 2 * cab + 2 * d * (sa + sb)
    if p2 >= 0:
        p = math.sqrt(p2)
        t2 = math.atan2(-ca - cb, d + sa + sb) - math.atan2(-2, p)
        words.append(("LSR", md(-al + t2), p, md(-md(be) + t2)))
    p2 = d * d - 2 + 2 * cab - 2 * d * (sa + sb)
    if p2 >= 0:
        p = math.sqrt(p2)
        t2 = math.atan2(ca + cb, d - sa - sb) - math.atan2(2, p)
        words.append(("RSL", md(al - t2), p, md(be - t2)))
    c = (6 - d * d + 2 * cab + 2 * d * (sa - sb)) / 8
    if abs(c) <= 1:
        p = md(TAU - math.acos(c))
        t = md(al - math.atan2(ca - cb, d - sa + sb) + p / 2)
        words.append(("RLR", t, p, md(al - be - t + p)))
    c = (6 - d * d + 2 * cab + 2 * d * (sb - sa)) / 8
    if abs(c) <= 1:
        p = md(TAU - math.acos(c))
        t = md(-al - math.atan2(ca - cb, d + sa - sb) + p / 2)
        words.append(("LRL", t, p, md(be - al - t + p)))
    pool = [w for w in words if only is None or w[0] in only]
    if not pool:
        return None
    w, *ls = min(pool, key=lambda x: x[1] + x[2] + x[3])
    total = sum(ls)
    out = []
    for i in range(n + 1):
        left, x, y, h = total * i / n, p0[0], p0[1], th0
        for kind, seg in zip(w, ls, strict=True):
            u = min(left, seg)
            if kind == "S":
                x, y = x + u * r * math.cos(h), y + u * r * math.sin(h)
            elif kind == "L":
                x, y, h = x + r * (math.sin(h + u) - math.sin(h)), y + r * (-math.cos(h + u) + math.cos(h)), h + u
            else:
                x, y, h = x + r * (-math.sin(h - u) + math.sin(h)), y + r * (math.cos(h - u) - math.cos(h)), h - u
            left -= u
            if left <= 0:
                break
        out.append((x, y))
    return np.asarray(out)


def _resample(pts: np.ndarray, n: int) -> np.ndarray:
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    acc = np.concatenate([[0.0], np.cumsum(seg)])
    d = np.linspace(0, acc[-1], n + 1)
    return np.stack([np.interp(d, acc, pts[:, 0]), np.interp(d, acc, pts[:, 1])], -1)


def velocity_plan(pts: np.ndarray) -> np.ndarray:
    """按路线定快慢：每一处按弯的急缓限速，两头为 0，前后加减速有上限，再抹平一点。返回每个点的时刻。"""
    n = len(pts)
    ds = np.concatenate([[0.0], np.linalg.norm(np.diff(pts, axis=0), axis=1)])
    cap = np.zeros(n)
    a, b, c = pts[:-2], pts[1:-1], pts[2:]
    ab, bc, ac = np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(c - a, axis=1)
    area = np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]))
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(area > 1e-9, ab * bc * ac / (2 * area), np.inf)
    cap[1:-1] = np.minimum(V_MAX, np.sqrt(A_TURN * r))
    for k in range(1, n - 1):  # 限速本身也抹平一点
        cap[k] = min(cap[k], (cap[k - 1] + cap[k] + cap[k + 1]) / 3)
    v = cap.copy()
    v[0] = v[-1] = 0.0
    for k in range(1, n):
        v[k] = min(v[k], math.sqrt(v[k - 1] ** 2 + 2 * A_LONG * ds[k]))
    for k in range(n - 2, -1, -1):
        v[k] = min(v[k], math.sqrt(v[k + 1] ** 2 + 2 * A_LONG * ds[k + 1]))
    for _ in range(4):  # 加速度不突变
        o = v.copy()
        v[1:-1] = np.minimum(o[1:-1] * 1.02, (o[:-2] + 2 * o[1:-1] + o[2:]) / 4)
    mid = np.maximum(1.0, (v[:-1] + v[1:]) / 2)
    return np.concatenate([[0.0], np.cumsum(ds[1:] / mid)])


def plan(start: Point, heading: float | None, target: Point, bounds: Bounds, after: Point | None = None) -> Glide:
    """从 start（游过来的方向 heading；None = 刚出现，朝着目标）游到 target。after：已经知道的再下一个点（连着做）。"""
    p0, p1 = (float(start[0]), float(start[1])), (float(target[0]), float(target[1]))
    chord = math.dist(p0, p1)
    ca = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
    if chord < 2:
        return Glide(np.asarray([p0, p1]), np.asarray([0.0, 0.0]), heading if heading is not None else ca)
    a0 = ca if heading is None else heading
    ends = ca + np.arange(72) / 72 * TAU - math.pi
    r = radius_for(chord)  # 弯的力度：一部分按距离，一部分按这段的最小半径（近处跟着变小）
    h0s = np.asarray([chord * f for f in (0.3, 0.45, 0.6, 0.8, 1, 1.4, 2)] + [r * f for f in (1.1, 1.9, 3, 4.4)], float)
    h1s = np.asarray([chord * f for f in (0.25, 0.4, 0.55, 0.8)] + [r * f for f in (0.85, 1.5, 2.5)], float)
    cost = _score(p0, p1, a0, ends, h0s, h1s, 100, bounds)
    flat = cost.reshape(len(ends), -1)
    per = flat.min(1)
    if after is not None and math.dist(p1, after) >= 2:  # 往后多看一步：到这里的方向要让下一段也好走
        q2 = (float(after[0]), float(after[1]))
        c2 = max(1.0, math.dist(p1, q2))
        ca2 = math.atan2(q2[1] - p1[1], q2[0] - p1[0])
        ends2 = ca2 + np.arange(24) / 24 * TAU - math.pi
        r2 = radius_for(c2)
        g0 = np.asarray([0.45 * c2, 0.8 * c2, 1.4 * c2, 1.9 * r2])
        g1 = np.asarray([0.4 * c2, 0.8 * c2, 1.5 * r2])
        look = np.array([_score(p1, q2, a, ends2, g0, g1, 40, bounds).min() if per[i] < 1000 else 0.0
                         for i, a in enumerate(ends)])
        per = per + np.minimum(look, 30.0)
    i = int(np.argmin(per))
    if flat[i].min() < 1000:
        j = int(np.argmin(flat[i]))
        h0, h1 = h0s[j // len(h1s)], h1s[j % len(h1s)]
        end = float(ends[i])
        p0a, p1a = np.asarray(p0), np.asarray(p1)
        c1 = p0a + h0 * np.array([math.cos(a0), math.sin(a0)])
        c2 = p1a - h1 * np.array([math.cos(end), math.sin(end)])
        pts = _bezier(p0a, c1, c2, p1a, np.linspace(0, 1, SAMPLES + 1))
    else:
        r_min = radius_for(chord)
        turn = _same_turn(p0, a0, p1, bounds, r_min)
        if turn is not None:
            pts, end = _resample(turn[0], SAMPLES), float(turn[1])
        else:
            best = None
            for k in range(36):
                end_k = ca + k / 36 * TAU - math.pi
                cand = _dubins(p0, a0, p1, end_k, r_min, SAMPLES, ("LSL", "RSR"))  # 先不拐 S 的
                if cand is None:
                    cand = _dubins(p0, a0, p1, end_k, r_min, SAMPLES)
                if cand is None:
                    continue
                length = float(np.linalg.norm(np.diff(cand, axis=0), axis=1).sum()) + (0 if _inside(cand, bounds) else 1e4)
                if best is None or length < best[0]:
                    best = (length, cand, end_k)
            pts, end = best[1], best[2]
    pts = np.asarray(pts, float)
    pts[0], pts[-1] = p0, p1
    return Glide(pts, velocity_plan(pts), end)


class Glider:
    """记着光标现在在哪、朝哪，一段一段往下游。"""

    def __init__(self, bounds: Bounds) -> None:
        self.bounds = bounds
        self.pos: Point | None = None
        self.heading: float | None = None

    def to(self, target: Point, after: Point | None = None) -> Glide:
        start = self.pos if self.pos is not None else target
        g = plan(start, self.heading, target, self.bounds, after)
        self.pos, self.heading = (float(target[0]), float(target[1])), g.heading
        return g

    def jumped(self, pos: Point) -> None:
        """光标被别的东西挪走了（你动了鼠标）：从那里重新开始，方向不记。"""
        self.pos, self.heading = (float(pos[0]), float(pos[1])), None
