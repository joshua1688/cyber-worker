"""滚动截图（scrolling capture）：一屏一屏滚着截的图合成一整张给用户看的长图。

和 longshot 的区别：longshot 拼出来只为认字，这里拼出来是成品，所以要去掉遮挡：悬浮按钮、半透明的顶栏每屏都在同一个地方，
内容却在动。每下少滚一些，同一行内容至少出现在两屏里，被挡住的像素从没挡住的那一屏取（occlusion removal）。
对齐用 longshot 的 scrolled。这里只管算，滚动在调用方。
"""
from __future__ import annotations

from itertools import pairwise

import cv2
import numpy as np

from cyber_worker.automation.vision.longshot import MIN_NEW, fixed_edges, gray, moving_columns, scrolled

# 每下滚可见高度的这么多，轮着来：都不到一半，每行至少两屏里有。几种距离不一样是为了认悬浮块：被它挡住的内容在另一屏的
# 位置差一个滚动量，那里是空白底色时也像「没跟着走」；距离在变，这种假位置就对不到一起
STEPS = (0.30, 0.45, 0.37)
STILL_TOL = 6.0      # 同一个位置两屏差这么多以内：没动
MOVED_TOL = 14.0     # 跟着内容走的话该是什么样，和实际差这么多以上：没跟着走
SURE = 0.8           # 第一遍：比过的几次里有这么大比例都说「没跟着走」，肯定是悬浮的
VOTES = 0.5          # 第二遍：去掉由肯定的那些造成的假位置以后，过半就算
VOTES_MIN = 2        # 至少这么多次都这么说：只有两屏时分不清是悬浮的还是碰巧一样
OVERLAY_MIN = 120    # 悬浮的一块至少这么多像素，再小是噪点
OVERLAY_MAX = 0.15   # 悬浮的一块最多占画面这么大，再大多半是认错了（一大片重复的内容）
BAR_THIN, BAR_SHORT, BAR_SOLID = 4, 10, 0.8  # 滚动条滑块：至少这么宽、这么高（像素），里面填满这么多
GROW = 7             # 悬浮块往外放宽几像素：边上有阴影、抗锯齿
CLOSE = 25           # 悬浮块里和背景一样颜色的洞补上


def clear_bar(img: np.ndarray, wide: int) -> None:
    """抹掉最右边的滚动条滑块（原地改）：一截实心的竖条，和左边的内容隔着滑道。连着左边的（气泡、顶栏）、不实心的（字）不动。"""
    if img.shape[1] <= wide * 2 or not len(img):
        return
    strip = img[:, -wide:]
    base = np.median(strip, axis=0)  # 每一列平常的颜色：滑道、底色
    odd = (np.abs(strip.astype(np.int16) - base).max(axis=2) > STILL_TOL).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(odd, connectivity=8)
    for k in range(1, n):
        x, y, w, h, area = stats[k]
        if x > 0 and w >= BAR_THIN and h >= BAR_SHORT and h > w and area >= BAR_SOLID * w * h:
            part = np.zeros_like(odd)
            part[max(0, y - 1):y + h + 1, max(0, x - 1):x + w + 1] = 1  # 连边上半透明的一圈
            rows, cols = np.nonzero(part)
            strip[rows, cols] = base[cols]


class ScrollCapture:
    """add 一屏一屏喂（从上往下）；image() 合成。每屏压成 PNG 放着，几十屏也不占多少内存。"""

    def __init__(self) -> None:
        self.gaps: list[int] = []  # 没接上的地方在内容的第几行
        self.unsure = 0            # 有几处内容重复、位置拿不准
        self.tops: list[int] = []  # 每屏的第 0 行是内容的第几行
        self.shift: int | None = None
        self._frames: list[bytes] = []
        self._last: np.ndarray | None = None
        self._size: tuple[int, int] | None = None
        self._edges: list[tuple[int, int]] = []
        self._shifts: list[int] = []
        self._jumps: set[int] = set()  # 第几屏是硬接上的：和前一屏没有重叠
        self.span: tuple[int, int] | None = None  # 在滚的那一栏（列的范围）：左右不动的栏不要

    def __len__(self) -> int:
        return len(self._frames)

    @property
    def body(self) -> int:
        """滚动的那块有多高（像素）。"""
        if self._size is None:
            return 0
        head, foot = self.edges
        return self._size[0] - head - foot

    @property
    def edges(self) -> tuple[int, int]:
        """顶上、底下各有多少行从头到尾没动过：空白行会碰巧一样，所以取最少的。"""
        return (min(h for h, _ in self._edges), min(f for _, f in self._edges)) if self._edges else (0, 0)

    def add(self, frame: np.ndarray, expect: int | None = None, force: bool = False) -> str:
        """喂一屏，回 "new"（接上了）/ "still"（没滚动）/ "lost"（对不上，这一屏没收，滚回去一点重截）。
        force：对不上也收下，当成紧挨着，记一处没接上。"""
        frame = frame[:, :, :3] if frame.ndim == 3 else cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
        self.shift = None
        if self._last is None or self._size is None:
            self._size = (frame.shape[0], frame.shape[1])
            self._keep(frame, 0)
            return "new"
        if self.span is None:
            if frame.shape[:2] != self._size:
                raise ValueError("滚着截的时候窗口大小变了")
            span = moving_columns(gray(self._last), gray(frame))
            if span is None:  # 哪一列都没变：没滚动
                return "still"
            self._narrow(span)
        assert self.span is not None and self._last is not None
        if frame.shape[0] != self._size[0] or frame.shape[1] < self.span[1]:
            raise ValueError("滚着截的时候窗口大小变了")
        frame = frame[:, self.span[0]:self.span[1]]
        a, b = gray(self._last), gray(frame)
        head, foot = fixed_edges(a, b)
        height = self._size[0]
        if head + foot + MIN_NEW >= height:
            return "still"
        usual = int(np.median(self._shifts)) if self._shifts else None
        got = scrolled(a[head:height - foot], b[head:height - foot], True, usual, expect)
        if got is None:
            if not force:
                return "lost"
            self.gaps.append(self.tops[-1] + height - foot)
            self._jumps.add(len(self.tops))
            self._edges.append((head, foot))
            self._keep(frame, self.tops[-1] + height - head - foot)
            return "new"
        shift, sure = got
        if shift < MIN_NEW:
            return "still"
        self.shift = shift
        self._shifts.append(shift)
        self.unsure += not sure
        self._edges.append((head, foot))
        self._keep(frame, self.tops[-1] + shift)
        return "new"

    def only(self, columns: tuple[int, int]) -> None:
        """只留这几列（窗口里的一个小框在滚）：第一屏也裁掉，往后喂进来的照样喂整屏。"""
        self._narrow(columns)

    def _narrow(self, span: tuple[int, int]) -> None:
        """看出是哪一栏在滚：第一屏也只留这一栏。"""
        assert self._size is not None
        first = self._frame(0)[:, span[0]:span[1]]
        self.span, self._size = span, (self._size[0], span[1] - span[0])
        self._frames, self.tops = [], []
        self._keep(first, 0)

    def _keep(self, frame: np.ndarray, top: int) -> None:
        ok, data = cv2.imencode(".png", frame, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise ValueError("这一屏存不了")
        self._frames.append(data.tobytes())
        self.tops.append(top)
        self._last = frame

    def _frame(self, i: int) -> np.ndarray:
        img = cv2.imdecode(np.frombuffer(self._frames[i], np.uint8), cv2.IMREAD_COLOR)
        assert img is not None
        return img

    def overlay(self) -> np.ndarray:
        """悬浮在内容上面、不跟着滚的那些像素（bool，和一屏一样大）。"""
        assert self._size is not None
        if len(self._frames) <= VOTES_MIN:
            return np.zeros(self._size, bool)
        sure = self._blocks(*self._votes(None), SURE)
        return sure | self._blocks(*self._votes(sure), VOTES) if sure.any() else sure

    def _votes(self, known: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
        """每个像素：几次「没跟着内容走」、一共比了几次。相邻两屏对不上的地方两头总有一头被挡着，光看一对分不出是哪头；
        known：已经认出来的悬浮块，另一头是它的就不算。"""
        assert self._size is not None
        height, width = self._size
        votes, seen = np.zeros((height, width), np.uint16), np.zeros((height, width), np.uint16)
        head, foot = self.edges
        last = gray(self._frame(0))
        for i, (top, after) in enumerate(pairwise(self.tops)):
            now, shift = gray(self._frame(i + 1)), after - top
            if shift < height - head - foot and i + 1 not in self._jumps:
                here, there = slice(head, height - foot - shift), slice(head + shift, height - foot)
                still = np.abs(now - last) <= STILL_TOL
                moved = np.abs(now[here] - last[there]) > MOVED_TOL  # 后一屏的 here 就是前一屏的 there
                for part, other in ((here, there), (there, here)):
                    fair = np.ones_like(moved) if known is None else ~known[other]
                    votes[part] += still[part] & moved & fair
                    seen[part] += fair
            last = now
        return votes, seen

    @staticmethod
    def _blocks(votes: np.ndarray, seen: np.ndarray, share: float) -> np.ndarray:
        """票数够的像素连成一块一块，去掉噪点和大得不像的，往外放宽一点。"""
        height, width = votes.shape
        mask = ((votes >= VOTES_MIN) & (votes >= share * seen)).astype(np.uint8)
        closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((CLOSE, CLOSE), np.uint8))
        out = np.zeros((height, width), bool)
        n, _labels, stats, _ = cv2.connectedComponentsWithStats(closed)
        for x, y, w, h, area in stats[1:n]:
            if area >= OVERLAY_MIN and w * h <= OVERLAY_MAX * height * width:
                out[max(0, y - GROW):y + h + GROW, max(0, x - GROW):x + w + GROW] = True
        return out

    def image(self, start: int | None = None, end: int | None = None, bars: bool = True,
              bar_wide: int = 0) -> np.ndarray | None:
        """合成：顶栏 + 内容的第 start 行到第 end 行（不写就是全部）+ 底栏（输入框），像一个很高的窗口；
        bars=False 只要内容。每行优先取它最靠近画面中间的那一屏（离半透明的顶栏、底栏最远），
        那一屏里被悬浮块挡住的像素换别的屏；每一屏都挡着的（最后一屏的底下）才照原样。
        bar_wide：最右边这么多列里有滚动条：每屏位置不一样，拼起来是一截一截的，抹掉。"""
        if not self._frames or self._size is None:
            return None
        if len(self._frames) == 1:  # 一屏就放得下：整个窗口就是要的
            img = self._frame(0) if bars else self._frame(0)[max(0, start or 0):end]
            if bar_wide:
                clear_bar(img, bar_wide)
            return img
        height, width = self._size
        head, foot = self.edges
        first, last = head, self.tops[-1] + height - foot  # 内容从第几行到第几行
        out = np.zeros((last - first, width, 3), np.uint8)
        best = np.full((last - first, width), np.inf, np.float32)  # 每个像素现在取的那一屏有多不合适
        masked = self.overlay()
        middle = (head + height - foot) / 2
        off = np.abs(np.arange(head, height - foot) - middle).astype(np.float32)[:, None]
        inside = cv2.erode(masked.astype(np.uint8), np.ones((2 * GROW + 1, 2 * GROW + 1), np.uint8))
        block = masked.astype(np.float32) + inside  # 每一屏都挡着时，宁可取放宽出来的那圈边，不取正中间
        cost = off + block[head:height - foot] * np.float32(height * 2)
        top_bar = bottom_bar = np.zeros((0, width, 3), np.uint8)
        for i, top in enumerate(self.tops):
            img = self._frame(i)
            if i == 0:
                top_bar = img[:head]
            if i == len(self.tops) - 1:
                bottom_bar = img[height - foot:]
            at = slice(top, top + height - head - foot)
            better = cost < best[at]
            out[at][better] = img[head:height - foot][better]
            best[at] = np.where(better, cost, best[at])
        a = 0 if start is None else min(max(0, start - first), len(out) - 1)
        b = len(out) if end is None else max(a + 1, min(len(out), end - first))
        img = np.vstack([top_bar, out[a:b], bottom_bar]) if bars else out[a:b]
        if bar_wide:
            clear_bar(img, bar_wide)
        return img
