"""多目标跟踪（multi-object tracking），SORT / ByteTrack 那一路的做法，所有游戏共用。

- 每样东西一个卡尔曼滤波（Kalman filter），状态是框中心的位置和速度（匀速模型，加速度当噪声）；
  帧间隔按每帧记下的时间算，帧时间抖、帧间隔不均匀都没关系。
- 每一帧先把所有跟踪往前预测，再和这一帧切出来的东西配对：代价是 1 − IoU（预测框和检测框的重叠），
  用匈牙利算法（Hungarian / Kuhn–Munkres）求总代价最小的配法；宽、高要分别对得上（扁长的地面不会接成跳走的我）。
  IoU 太小没配上的（又小又快的东西），再按中心距离配一轮（ByteTrack 的第二轮）。
- 每次更新后记下滤波后的状态（位置、速度）。认自己用多步预测残差（multi-step prediction residual）：
  从某一刻的状态照匀速往后推一段，实际位置偏离推算多远（`drift`）。一直照原来动法走的东西偏得少；
  被按键打断原来动法的东西偏得多。每一步的新息（NIS）也记着，调试用。
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np

Box = tuple[float, float, float, float]  # x, y, w, h

ACCEL = 400.0  # 过程噪声：加速度大约这么大（像素/秒²）算正常
MEASURE = 2.0  # 测量噪声：切出来的框中心大约差这么多像素
START_SPEED = 300.0  # 新跟踪速度不知道：先当成这么大的不确定（像素/秒）
MIN_IOU = 0.1  # 预测框和检测框重叠到这么多才能按 IoU 配
REACH = 1.0  # 第二轮：中心距离不超过自己大小的这么多倍
SIZE = 2.0  # 宽、高分别最多差这么多倍
MAX_AGE = 0.25  # 这么久（秒）没配上就不再接


def iou(a: Box, b: Box) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    return inter / max(a[2] * a[3] + b[2] * b[3] - inter, 1e-9)


def assign(cost: np.ndarray) -> list[tuple[int, int]]:
    """线性指派（Hungarian，最短增广路写法）：行配列，总代价最小。代价为 inf 的不配。返回 [(行, 列)]。"""
    n_rows, n_cols = cost.shape
    if n_rows == 0 or n_cols == 0:
        return []
    big = (np.nanmax(cost[np.isfinite(cost)]) + 1) * (n_rows + n_cols) if np.isfinite(cost).any() else 1.0
    n = max(n_rows, n_cols)
    c = np.full((n, n), big)
    c[:n_rows, :n_cols] = np.where(np.isfinite(cost), cost, big)
    u, v = np.zeros(n + 1), np.zeros(n + 1)
    p = np.zeros(n + 1, int)  # p[j] = 配给第 j 列的行（1 起）
    way = np.zeros(n + 1, int)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv = np.full(n + 1, np.inf)
        used = np.zeros(n + 1, bool)
        while True:
            used[j0] = True
            i0 = p[j0]
            cur = c[i0 - 1] - u[i0] - v[1:]
            free = ~used[1:]
            better = free & (cur < minv[1:])
            minv[1:][better] = cur[better]
            way[1:][better] = j0
            cand = np.where(free, minv[1:], np.inf)
            j1 = int(np.argmin(cand)) + 1
            delta = cand[j1 - 1]
            u[p[used]] += delta
            v[used] -= delta
            minv[1:][free] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
    out = []
    for j in range(1, n + 1):
        i = p[j] - 1
        if i < n_rows and j - 1 < n_cols and np.isfinite(cost[i, j - 1]):
            out.append((int(i), j - 1))
    return out


class Kalman:
    """框中心的匀速卡尔曼滤波：状态 [cx, cy, vx, vy]。"""

    def __init__(self, t: float, box: Box) -> None:
        cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
        self.x = np.array([cx, cy, 0.0, 0.0])
        self.P = np.diag([MEASURE ** 2, MEASURE ** 2, START_SPEED ** 2, START_SPEED ** 2])
        self.t = t

    def _at(self, t: float) -> tuple[np.ndarray, np.ndarray]:
        dt = max(0.0, t - self.t)
        F = np.eye(4)
        F[0, 2] = F[1, 3] = dt
        q = ACCEL ** 2
        Q = q * np.array([[dt ** 4 / 4, 0, dt ** 3 / 2, 0], [0, dt ** 4 / 4, 0, dt ** 3 / 2],
                          [dt ** 3 / 2, 0, dt ** 2, 0], [0, dt ** 3 / 2, 0, dt ** 2]])
        return F @ self.x, F @ self.P @ F.T + Q

    def predict(self, t: float) -> tuple[float, float]:
        x, _ = self._at(t)
        return float(x[0]), float(x[1])

    def update(self, t: float, box: Box) -> float:
        """吃进一个观测，返回这次的 NIS（新息的马氏距离平方，2 个自由度）。"""
        x, P = self._at(t)
        z = np.array([box[0] + box[2] / 2, box[1] + box[3] / 2])
        y = z - x[:2]
        S = P[:2, :2] + np.eye(2) * MEASURE ** 2
        Si = np.linalg.inv(S)
        K = P[:, :2] @ Si
        self.x = x + K @ y
        self.P = (np.eye(4) - K @ np.hstack([np.eye(2), np.zeros((2, 2))])) @ P
        self.t = t
        return float(y @ Si @ y)


@dataclass
class Track:
    id: int
    path: list[tuple[float, Box, object]]  # (时间, 框, 标签)
    kf: Kalman
    nis: list[tuple[float, float]] = field(default_factory=list)  # (时间, 那次更新的 NIS)
    states: list[tuple[float, tuple[float, float, float, float]]] = field(default_factory=list)  # (时间, cx, cy, vx, vy)

    @property
    def box(self) -> Box:
        return self.path[-1][1]

    def predicted(self, t: float) -> Box:
        cx, cy = self.kf.predict(t)
        _, _, w, h = self.box
        return (cx - w / 2, cy - h / 2, w, h)


def _sizes_fit(a: Box, b: Box) -> bool:
    return all(1 / SIZE <= max(p, 1.0) / max(q, 1.0) <= SIZE for p, q in ((a[2], b[2]), (a[3], b[3])))


class Tracker:
    def __init__(self) -> None:
        self.tracks: list[Track] = []
        self._next = 0

    def step(self, t: float, items: Iterable[tuple[Box, object]]) -> None:
        items = list(items)
        live = [k for k, tr in enumerate(self.tracks) if t - tr.path[-1][0] <= MAX_AGE]
        boxes = {k: self.tracks[k].predicted(t) for k in live}
        cost = np.full((len(live), len(items)), np.inf)
        for r, k in enumerate(live):
            for c, (b, _) in enumerate(items):
                if _sizes_fit(self.tracks[k].box, b) and (o := iou(boxes[k], b)) >= MIN_IOU:
                    cost[r, c] = 1 - o
        pairs = assign(cost)
        took_r = {r for r, _ in pairs}
        took_c = {c for _, c in pairs}
        rest_r = [r for r in range(len(live)) if r not in took_r]
        rest_c = [c for c in range(len(items)) if c not in took_c]
        if rest_r and rest_c:  # 第二轮：又小又快、预测框和检测框不重叠的，按中心距离配
            cost2 = np.full((len(rest_r), len(rest_c)), np.inf)
            for i, r in enumerate(rest_r):
                p = boxes[live[r]]
                for j, c in enumerate(rest_c):
                    b = items[c][0]
                    size = max(p[2], p[3], b[2], b[3], 1.0)
                    d = math.hypot(p[0] + p[2] / 2 - b[0] - b[2] / 2, p[1] + p[3] / 2 - b[1] - b[3] / 2)
                    if d <= REACH * size and _sizes_fit(self.tracks[live[r]].box, b):
                        cost2[i, j] = d / size
            for i, j in assign(cost2):
                pairs.append((rest_r[i], rest_c[j]))
                took_c.add(rest_c[j])
        for r, c in pairs:
            tr = self.tracks[live[r]]
            b, tag = items[c]
            tr.nis.append((t, tr.kf.update(t, b)))
            tr.path.append((t, b, tag))
            tr.states.append((t, tuple(float(v) for v in tr.kf.x)))  # type: ignore[arg-type]
        for c, (b, tag) in enumerate(items):
            if c not in took_c:
                self.tracks.append(Track(self._next, [(t, b, tag)], Kalman(t, b)))
                self._next += 1


def drift(tr: Track, t0: float, t1: float) -> float | None:
    """从 t0 那一刻的状态（中心位置 + 卡尔曼估的速度）照匀速往后推，(t0, t1] 里实际中心偏离推算最远多少像素。
    t0 之前还没跟到或这段没看到它，返回 None。"""
    known = [x for t, x in tr.states if t <= t0]
    if not known:
        return None
    s0 = [t for t, _ in tr.states if t <= t0][-1]
    cx, cy, vx, vy = known[-1]
    far = [math.hypot(b[0] + b[2] / 2 - (cx + vx * (t - s0)), b[1] + b[3] / 2 - (cy + vy * (t - s0)))
           for t, b, _ in tr.path if t0 < t <= t1]
    return max(far) if far else None


def surprise(tr: Track, t0: float, t1: float) -> float:
    """这条跟踪在 (t0, t1] 里最大的 NIS：这段时间它最「出乎意料」的那一下。没更新返回 0。"""
    return max((v for t, v in tr.nis if t0 < t <= t1), default=0.0)


def at_time(tr: Track, t: float) -> Box | None:
    before = [b for s, b, _ in tr.path if s <= t]
    return before[-1] if before else None


def updates(tr: Track, t0: float, t1: float) -> int:
    return sum(1 for t, _ in tr.nis if t0 < t <= t1)


def nearest(tracks: Sequence[Track], box: Box, t: float, reach: float = 3.0) -> Track | None:
    """t 那一刻最像 box 的跟踪（重新认出同一样东西，re-identification）：先看重叠（IoU 至少 0.3），
    没有就找宽高对得上、中心离得最近的（不超过自己大小的 reach 倍：两次之间它自己会走、会掉）。"""
    best, score = None, 0.3
    for tr in tracks:
        b = at_time(tr, t)
        if b is not None and (s := iou(b, box)) >= score:
            best, score = tr, s
    if best is not None:
        return best
    size = max(box[2], box[3], 1.0)
    near, dist = None, reach * size
    for tr in tracks:
        b = at_time(tr, t)
        if b is None or not _sizes_fit(b, box):
            continue
        d = math.hypot(b[0] + b[2] / 2 - box[0] - box[2] / 2, b[1] + b[3] / 2 - box[1] - box[3] / 2)
        if d <= dist:
            near, dist = tr, d
    return near
