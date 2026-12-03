"""游戏视口（viewport）：所有控制器共用的那一路游戏画面。

- 观测归一化（observation normalisation）：开局定下输出大小，之后不管窗口开多大，交出去的画面一直是这个大小。
  控制器里按像素调的判断（多大算我、跳多高、一格多宽）就不随窗口变。
- 视口跟踪：窗口大小变了，拿变之前的游戏画面在新窗口里按不同大小去找（多尺度模板匹配），找到就换成新的区域；
  找不到就按窗口大小等比例换算。只看画面，不用知道是什么游戏。
- 控制器正在量东西（起跳到落地）时设 holding，等它放开再换；这期间先按比例换算着交画面。

坐标：box 是窗口里的点坐标 (x0, y0, x1, y1)，和 env.stream 的整窗画面一致。
"""

from __future__ import annotations

import threading
import time

import cv2
import numpy as np

from . import env

SIZE_EVERY = 0.5  # 隔多久查一次窗口大小（秒）
SETTLE = 0.4  # 窗口大小这么久不再变才重新对位（拖着改大小时一路在变）
MATCH_MIN = 0.55  # 模板匹配的把握至少这么多才用找到的位置
COARSE_SIDE = 480  # 粗找时整窗缩到长边这么多像素
SWEEP = np.geomspace(0.5, 2.0, 29)  # 粗找时试的大小比例，每档差 5%（再加上按窗口算出来的那几个）
REFINE = np.geomspace(0.94, 1.06, 13)  # 细找时在粗找的比例附近再试，每档差 1%
REFINE2 = np.geomspace(0.985, 1.015, 7)  # 最后再细一轮，每档差 0.5%


def out_size(box, max_side: int | None) -> tuple[int, int]:
    """输出画面的大小：游戏区域本身的大小，长边超过 max_side 就等比例缩到 max_side。"""
    w, h = box[2] - box[0], box[3] - box[1]
    k = min(1.0, max_side / max(w, h)) if max_side else 1.0
    return max(1, round(w * k)), max(1, round(h * k))


def scaled_box(box, old: tuple[int, int], new: tuple[int, int]):
    """窗口从 old 变成 new（宽, 高）：区域按比例换算（找不到画面时的后备）。"""
    kx, ky = new[0] / old[0], new[1] / old[1]
    x0, y0, x1, y1 = box
    return (round(x0 * kx), round(y0 * ky), round(x1 * kx), round(y1 * ky))


def _gray(f: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(f, cv2.COLOR_RGB2GRAY) if f.ndim == 3 else f


def _best(img: np.ndarray, tpl: np.ndarray) -> tuple[float, tuple[int, int]]:
    if tpl.shape[0] > img.shape[0] or tpl.shape[1] > img.shape[1] or min(tpl.shape[:2]) < 8:
        return -1.0, (0, 0)
    if float(tpl.std()) < 1.0:  # 一片纯色：哪儿都一样，没法找
        return -1.0, (0, 0)
    r = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
    _, score, _, at = cv2.minMaxLoc(r)
    return float(score), (int(at[0]), int(at[1]))


def relocate(before: np.ndarray, box, after: np.ndarray):
    """窗口变了以后游戏画面在哪：before 是变之前的整窗画面、box 是那时的区域，after 是变之后的整窗画面。
    返回 (新区域, 把握)；找不到返回 (None, 把握)。"""
    x0, y0, x1, y1 = box
    ref = _gray(before[max(0, y0):y1, max(0, x0):x1])
    img = _gray(after)
    if ref.size == 0 or img.size == 0:
        return None, 0.0
    H, W = img.shape
    d = min(1.0, COARSE_SIDE / max(H, W))
    small = cv2.resize(img, (max(1, round(W * d)), max(1, round(H * d))), interpolation=cv2.INTER_AREA)
    bh, bw = before.shape[:2]
    guesses = {round(float(s), 3) for s in (*SWEEP, 1.0, W / bw, H / bh)}
    best = (-1.0, 1.0, (0, 0))
    for s in sorted(guesses):
        tw, th = round(ref.shape[1] * s * d), round(ref.shape[0] * s * d)
        if tw < 8 or th < 8:
            continue
        score, at = _best(small, cv2.resize(ref, (tw, th), interpolation=cv2.INTER_AREA))
        if score > best[0]:
            best = (score, s, at)
    score, s, at = best
    if score < MATCH_MIN:
        return None, max(score, 0.0)
    fine = (score, s, (round(at[0] / d), round(at[1] / d)))  # 粗找的位置换回原图，在附近细找两轮
    for steps, pad in ((REFINE, round(2 / d) + 2), (REFINE2, 4)):
        base_s, (cx, cy) = fine[1], fine[2]
        for f in steps:
            k = base_s * f
            tw, th = round(ref.shape[1] * k), round(ref.shape[0] * k)
            lx, ly = max(0, cx - pad), max(0, cy - pad)
            win = img[ly:ly + th + 2 * pad, lx:lx + tw + 2 * pad]
            sc, a = _best(win, cv2.resize(ref, (tw, th), interpolation=cv2.INTER_AREA))
            if sc > fine[0]:
                fine = (sc, k, (lx + a[0], ly + a[1]))
    score, s, (nx, ny) = fine
    nw, nh = round(ref.shape[1] * s), round(ref.shape[0] * s)
    return (nx, ny, nx + nw, ny + nh), score


class Viewport:
    """一路游戏画面：接口和 env.stream 一样（latest / newer / stop），交出去的画面大小固定。

    max_side：输出画面长边最多多少像素（None = 和开局时的区域一样大）。
    window_size：查窗口现在多大（点）；不给就用 env.window_size。"""

    def __init__(self, win, box, *, max_side: int | None = None, fps: int = 60, window_size=None, say=None):
        self.win, self.fps = win, fps
        self.box = tuple(int(v) for v in box)
        self.size = out_size(self.box, max_side)  # (宽, 高)，之后不变
        self.k = self.size[0] / (self.box[2] - self.box[0])  # 开局时输出像素 / 窗口点
        self.holding = False  # 控制器正在量东西：先别重新对位
        self.changes = 0  # 重新对位过几次：控制器看到它变了就把上一帧的比较作废
        self._size_of = window_size or (lambda: env.window_size(win))
        self._say = say or (lambda text: None)
        self._lock = threading.Lock()
        self._src = env.stream(win, fps=fps)
        self._win = self._size_of() or self._frame_size()
        self._last_whole: np.ndarray | None = None  # 最后一张对得上 box 的整窗画面：对位时拿它当样子
        self._pending: tuple[int, int] | None = None  # 窗口变成了这个大小、还没对位
        self._pending_at = 0.0
        self._interim = self.box  # 还没对位时先按比例换算的区域
        self._checked = 0.0
        self._stopped = False

    # ---------------- 和 env.stream 一样的接口 ----------------
    def latest(self):
        return self._serve(self._src.latest())

    def newer(self, than, timeout=1.0):
        return self._serve(self._src.newer(than, timeout))

    def stop(self):
        self._stopped = True
        self._src.stop()

    def to_window(self, x: float, y: float) -> tuple[float, float]:
        """输出画面上的一点 → 窗口里的点坐标（点按钮用）。"""
        x0, y0, x1, y1 = self.box
        return x0 + x * (x1 - x0) / self.size[0], y0 + y * (y1 - y0) / self.size[1]

    # ---------------- 里面 ----------------
    def _frame_size(self) -> tuple[int, int]:
        f = self._src.latest()[0]
        return (f.shape[1], f.shape[0]) if f is not None else (1, 1)

    def _serve(self, got):
        whole, t = got
        if whole is None:
            return None, t
        self._watch(whole)
        with self._lock:
            box = self.box if self._pending is None else self._interim
        x0, y0, x1, y1 = box
        H, W = whole.shape[:2]
        crop = whole[max(0, y0):min(H, y1), max(0, x0):min(W, x1)]
        if crop.size == 0:
            return None, t
        if (crop.shape[1], crop.shape[0]) == self.size:
            return crop, t
        return cv2.resize(crop, self.size, interpolation=cv2.INTER_AREA), t

    def _watch(self, whole: np.ndarray) -> None:
        now = time.monotonic()
        if now - self._checked < SIZE_EVERY:
            return
        self._checked = now
        size = self._size_of() or (whole.shape[1], whole.shape[0])
        if size != (self._pending or self._win):  # 又变了：重新等它停稳
            self._pending, self._pending_at = size, now
            self._interim = scaled_box(self.box, self._win, size)
            self._restart()
            return
        if self._pending is None:  # 没变：记下现在的样子（拷一份：分过来的画面在共享内存里，会被下一帧盖掉）
            self._last_whole = whole.copy()
        elif now - self._pending_at >= SETTLE and not self.holding:
            self._settle(whole)

    def _restart(self) -> None:
        """自己推流的：开局时输出大小定死了，窗口变了要重开一路；工作室分过来的画面自己会跟着窗口变。"""
        if env.shared() is None:
            self._src.stop()
            self._src = env.stream(self.win, fps=self.fps)

    def _settle(self, whole: np.ndarray) -> None:
        old, new = self._win, self._pending
        if new is None:
            return
        before = self._last_whole
        found, score = relocate(before, self.box, whole) if before is not None else (None, 0.0)
        with self._lock:
            self.box = found or self._interim
            self._win, self._pending = new, None
            self._last_whole = whole.copy()
            self.changes += 1
        how = f"按画面找到了（把握 {score:.0%}）" if found else "画面没找到，按窗口大小换算"
        self._say(f"  窗口从 {old[0]}×{old[1]} 变成 {new[0]}×{new[1]}：游戏区域换成 {self.box}，{how}")
