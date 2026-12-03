"""画面变化（change detection）：哪里变了、变的是什么，按区域通知关心这一块的人。不分平台、不分程序。

两路变化进同一条流（`ChangeFeed`）：
- 像素：每帧和上一帧比（截屏接口给了脏区域 dirty rects 就只比那几块），缩小成灰度逐格比，变了的格子按连通区域
  框成几块（`PixelChanges`）。一直在变的格子（光标闪、时钟、视频、转圈圈）记成背景噪声不报（volatility map）。
- 语义：程序自己报的变化（macOS 辅助功能通知、以后 Windows UI Automation 事件），带上是什么（弹出窗口、加载完）。

订阅按区域（region of interest）：动手后等结果的只关心那个窗口，监控只关心框的那块，游戏只关心分数那块。
等稳定用防抖（debounce / quiescence）：来了一阵变化，连着 quiet 秒没有新的才算稳定。
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

Box = tuple[float, float, float, float]  # x, y, w, h（和订阅方同一套坐标：屏幕上的点）

CELL = 8          # 比较时缩小成每 CELL×CELL 像素一格
DIFF = 18         # 一格灰度平均差到这么多算变了（压缩噪点、抗锯齿不算）
MIN_CELLS = 2     # 连起来少于这么多格的不报（一个像素的跳动）
JOIN = 2          # 隔着这么几格以内的变化算同一块（一段字逐字出来是一块，不是几十块）
VOLATILE = 0.6    # 一格最近 TAU 秒里有这么大比例的时间都在变：背景噪声（视频、动画、时钟），不报
FRAME_GAP = 0.1   # 一帧最多代表这么长时间在变
TAU = 3.0         # 「多常变」按这么长的时间算（按秒，不按帧：网页加载那一两秒里每帧都在变，不是噪声）
QUIET = 0.12      # 连着这么久没有新变化，算稳定
QUIET_CAP = 1.5   # 一直在变也最多等这么久
KEEP = 300        # 流里留最近多少条


@dataclass(frozen=True)
class Change:
    t: float                 # time.monotonic()
    box: Box | None          # 哪块变了（None = 说不出位置，比如「网页加载完了」）
    source: str              # pixels | ax
    kind: str = "content"    # content（像素变了）、window（弹出窗口）、menu、load、focus、value、layout……
    what: str = ""           # 程序报的名字、标题（有就带上）
    ref: object = None       # 程序报的那个控件（语义来源才有；摘要时再去问它是什么）


def overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


class PixelChanges:
    """一帧一帧喂进来，吐出这一帧哪几块变了（帧上的像素坐标）。"""

    def __init__(self) -> None:
        self._last: np.ndarray | None = None
        self._often: np.ndarray | None = None  # 每格「最近 TAU 秒里有多少时间在变」：0–1
        self._at = 0.0

    def feed(self, bgr: np.ndarray, dirty: list[Box] | None = None, t: float | None = None) -> list[Box]:
        h, w = bgr.shape[:2]
        small = cv2.resize(cv2.cvtColor(np.ascontiguousarray(bgr), cv2.COLOR_BGR2GRAY),
                           (max(1, w // CELL), max(1, h // CELL)), interpolation=cv2.INTER_AREA)
        t = time.monotonic() if t is None else t
        last, self._last = self._last, small
        dt, self._at = t - self._at, t
        if last is None or last.shape != small.shape:
            self._often = np.zeros(small.shape, np.float32)
            return []
        moved = cv2.absdiff(small, last) > DIFF
        if dirty is not None:  # 系统说只有这几块动过：别处的差是压缩噪点
            only = np.zeros_like(moved)
            for x, y, bw, bh in dirty:
                x0, y0 = int(x // CELL), int(y // CELL)
                only[y0:int((y + bh) // CELL) + 1, x0:int((x + bw) // CELL) + 1] = True
            moved &= only
        assert self._often is not None
        # 时间加权的滑动平均（帧率高低都一样）。画面不动时系统不来帧：两帧之间的空档按「没变」衰减，
        # 只把这一帧的间隔（最多 FRAME_GAP）算作在变；不然静了十秒后变一下，会被当成一直在变
        dt = max(0.0, dt)
        self._often *= float(np.exp(-dt / TAU))
        self._often += moved.astype(np.float32) * float(1 - np.exp(-min(dt, FRAME_GAP) / TAU))
        moved &= self._often < VOLATILE  # 最近几秒大半时间在变的格：噪声
        if not moved.any():
            return []
        joined = cv2.dilate(moved.astype(np.uint8), np.ones((2 * JOIN + 1, 2 * JOIN + 1), np.uint8))
        n, _labels, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
        boxes = []
        for i in range(1, n):
            x, y, bw, bh, _area = stats[i]
            if int(moved[y:y + bh, x:x + bw].sum()) < MIN_CELLS:
                continue
            # 膨胀多出来的边缩回去；格子换回像素
            x0, y0 = max(0, x + JOIN), max(0, y + JOIN)
            x1, y1 = min(small.shape[1], x + bw - JOIN), min(small.shape[0], y + bh - JOIN)
            if x1 <= x0 or y1 <= y0:
                x0, y0, x1, y1 = x, y, x + bw, y + bh
            boxes.append((float(x0 * CELL), float(y0 * CELL), float((x1 - x0) * CELL), float((y1 - y0) * CELL)))
        return boxes


class ChangeFeed:
    """一条变化流：谁都能往里报（像素、程序通知），谁都能按区域订阅、等稳定。线程安全。"""

    def __init__(self) -> None:
        self.seq = 0
        self._log: list[tuple[int, Change]] = []
        self._cond = threading.Condition()
        self._subs: dict[int, tuple[Callable[[], Box | None], Callable[[Change], None] | None]] = {}
        self._next_sub = 0

    def post(self, change: Change) -> None:
        with self._cond:
            self.seq += 1
            self._log = [*self._log[-(KEEP - 1):], (self.seq, change)]
            subs = list(self._subs.values())
            self._cond.notify_all()
        for _region, fn in subs:
            if fn is not None and _hits(change, _region()):
                try:
                    fn(change)
                except Exception:  # noqa: BLE001, S110 —— 一个订阅方出错不影响别人
                    pass

    def subscribe(self, region: Callable[[], Box | None], fn: Callable[[Change], None] | None = None) -> int:
        """订阅一块区域（每次现问：窗口会挪）。region 返回 None = 整个画面。返回编号，unsubscribe 用。"""
        with self._cond:
            self._next_sub += 1
            self._subs[self._next_sub] = (region, fn)
            return self._next_sub

    def unsubscribe(self, sub: int) -> None:
        with self._cond:
            self._subs.pop(sub, None)

    def since(self, after: int, region: Box | None = None) -> list[Change]:
        with self._cond:
            return [c for n, c in self._log if n > after and _hits(c, region)]

    def wait(self, after: int, timeout: float, region: Callable[[], Box | None] | None = None) -> bool:
        """等到 after 之后有落在这块区域里的变化（True），或者等满（False）。"""
        end = time.monotonic() + max(0.0, timeout)
        with self._cond:
            while True:
                where = region() if region is not None else None
                if any(n > after and _hits(c, where) for n, c in self._log):
                    return True
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cond.wait(left)

    def quiet(self, region: Callable[[], Box | None] | None = None, quiet: float = QUIET, cap: float = QUIET_CAP) -> int:
        """等这块区域的这一阵变化过去：连着 quiet 秒没有新的，最多 cap 秒。返回那时的序号。"""
        end = time.monotonic() + cap
        while True:
            seen = self.seq
            left = end - time.monotonic()
            if left <= 0 or not self.wait(seen, min(quiet, left), region):
                return self.seq


def _hits(change: Change, region: Box | None) -> bool:
    return region is None or change.box is None or overlaps(change.box, region)


def where_in(box: Box, frame: Box) -> str:
    """一块在窗口的哪个方位（说不出是什么控件时用）：左上、中间、右下……"""
    cx, cy = box[0] + box[2] / 2 - frame[0], box[1] + box[3] / 2 - frame[1]
    if box[2] * box[3] >= 0.6 * frame[2] * frame[3]:
        return "整个画面"
    col = "左" if cx < frame[2] / 3 else "右" if cx > frame[2] * 2 / 3 else ""
    row = "上" if cy < frame[3] / 3 else "下" if cy > frame[3] * 2 / 3 else ""
    return f"{col}{row}方" if col and row else f"{col or row}边" if col or row else "中间"



def _small_gray(img: np.ndarray) -> np.ndarray:
    g = img if img.ndim == 2 else cv2.cvtColor(np.ascontiguousarray(img), cv2.COLOR_BGR2GRAY)
    h, w = g.shape[:2]
    return cv2.resize(g, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)


def frame_energy(a: np.ndarray, b: np.ndarray) -> float:
    """两帧之间变了的像素占多大比例（帧差）：0 = 画面一点没变（停住、暂停、结束画面）。"""
    x, y = _small_gray(a), _small_gray(b)
    if x.shape != y.shape:
        return 1.0
    return float((cv2.absdiff(x, y) > DIFF).mean())


def foreground_share(before: list[np.ndarray], after: list[np.ndarray]) -> float:
    """背景建模（MOG2 高斯混合背景模型）：用 before 几帧学「平时什么样」（一直在动的地方也学进去），
    after 每帧里和背景不一样的前景占多大比例，取最大。整片画面换了（重开、切场景）接近 1。"""
    if not before or not after:
        return 0.0
    mog = cv2.createBackgroundSubtractorMOG2(history=max(2, len(before)), detectShadows=False)
    for f in before:
        mog.apply(_small_gray(f))
    return max(float((mog.apply(_small_gray(f), learningRate=0) > 0).mean()) for f in after)
