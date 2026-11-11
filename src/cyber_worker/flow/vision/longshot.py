"""长截图：一屏一屏滚着截，按相邻两张重叠的部分对齐，只接上新露出来的那一段，拼成一张长图。

评论区、聊天记录、搜索结果这类一屏看不完、控件里又读不到字的内容靠它：程序自己滚完拼好，再一次认字。
这里只管拼图（纯计算），滚动和认字在调用方。
"""

from __future__ import annotations

import cv2
import numpy as np

SAME_ROW = 1.5  # 两张图同一行的灰度平均差在这以内算没变（标题栏、输入框这类不跟着滚的）
BANDS = (96, 48, 24)  # 拿上一张贴边的这么高一条去下一张里找
FLAT = 4.0  # 这条的灰度起伏比这还小就是空白，认不出位置，换一条
MATCH = 0.92  # 找到的位置要这么像才算数
ODD_ROWS = 0.25  # 重叠的那一段里对不上的行超过这个比例，就不是这个位置（动图、光标会让少数行对不上）
CLEARLY = 0.03  # 两个位置对不上的行差得比这少，就分不出哪个对
MIN_NEW = 8  # 新露出来的不到这么多行，算没滚动


def _gray(frame: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32) if frame.ndim == 3 else frame.astype(np.float32)


def fixed_edges(a: np.ndarray, b: np.ndarray) -> tuple[int, int]:
    """两张图顶上、底下各有多少行一模一样（不跟着滚的标题栏、底栏）。整张都一样返回 (高, 0)。"""
    same = np.abs(a - b).mean(axis=1) <= SAME_ROW
    if same.all():
        return len(same), 0
    head = int(np.argmin(same))
    foot = int(np.argmin(same[::-1]))
    return head, foot


def _odd_rows(prev: np.ndarray, new: np.ndarray, shift: int, down: bool) -> float:
    """按滚了 shift 行来对，两张重叠的那一段里有多少比例的行对不上。只看一条会认错（界面上一样的条很多），要看整段。"""
    keep = len(prev) - shift
    if keep <= 0:
        return 1.0
    a, b = (prev[shift:], new[:keep]) if down else (prev[:keep], new[shift:])
    return float((np.abs(a - b).mean(axis=1) > SAME_ROW).mean())


def scrolled(prev: np.ndarray, new: np.ndarray, down: bool, usual: int | None = None) -> tuple[int, bool] | None:
    """内容滚过去了多少行（两张都是去掉固定边的灰度图），和这个数拿不拿得准。对不上返回 None：滚过头了，或者内容整个换了。
    拿上一张贴边的一条去下一张里找，找到的几个位置逐个核对整段重叠，取对得最好的。
    内容重复时（一样的话刷了好几屏）会有好几个位置对得一样好，从画面上分不出来：取最接近平时滚动量 usual 的，
    没有 usual 就取滚得多的（宁可重几行，不漏），并说拿不准。"""
    height = len(prev)
    shifts: set[int] = set()
    for band in BANDS:  # 翻页键一次差不多一整屏，重叠只有几十行：高的条放不下，矮的才找得到真正的位置，所以几种都找
        if band * 3 > height:
            continue
        edge = height - band if down else 0
        for step in range(4):  # 贴边的那条是空白就往里挪一点
            start = edge - step * band // 2 if down else edge + step * band // 2
            strip = prev[start:start + band]
            if strip.std() < FLAT:
                continue
            found = cv2.matchTemplate(new, strip, cv2.TM_CCOEFF_NORMED)[:, 0]
            shifts |= {int(start - y if down else y - start) for y in np.flatnonzero(found >= MATCH)}
            break
    scored = sorted((_odd_rows(prev, new, x, down), x) for x in shifts if x >= 0)
    if not scored or scored[0][0] > ODD_ROWS:
        return None
    best = [x for odd, x in scored if odd <= scored[0][0] + CLEARLY]
    if len(best) == 1:
        return best[0], True
    return (min(best, key=lambda x: abs(x - usual)) if usual else max(best)), False


class Long:
    """攒起来的长图。add 一张一张喂，返回这张带来了多少行新内容。"""

    def __init__(self, down: bool = True) -> None:
        self.down = down
        self.gaps = 0  # 有几处没对上（中间可能漏了或重了一小段）
        self.unsure = 0  # 有几处内容重复、接的位置拿不准（条数可能不准）
        self._shifts: list[int] = []  # 拿得准的那几次各滚了多少：滚动量平时差不多，拿不准时照它来
        self._last: np.ndarray | None = None
        self._head: np.ndarray | None = None  # 顶上不动的那一条，只留一份
        self._parts: list[np.ndarray] = []

    def add(self, frame: np.ndarray) -> int:
        if self._last is None:
            self._last = frame
            return frame.shape[0]
        prev, self._last = self._last, frame
        if prev.shape != frame.shape:  # 窗口大小变了：没法对齐，整张接上
            self._start(prev, 0, 0)
            self.gaps += 1
            return self._put(frame)
        a, b = _gray(prev), _gray(frame)
        head, foot = fixed_edges(a, b)
        if head + foot + MIN_NEW >= frame.shape[0]:  # 整张几乎没变：没滚动
            return 0
        self._start(prev, head, foot)
        end = frame.shape[0] - foot
        usual = int(np.median(self._shifts)) if self._shifts else None
        got = scrolled(a[head:end], b[head:end], self.down, usual)
        body = frame[head:end]
        if got is None:
            self.gaps += 1
            return self._put(body)
        shift, sure = got
        if sure:
            self._shifts.append(shift)
        else:
            self.unsure += 1
        if shift < MIN_NEW:
            return 0
        shift = min(shift, len(body))
        return self._put(body[len(body) - shift:] if self.down else body[:shift])

    def _start(self, first: np.ndarray, head: int, foot: int) -> None:
        if self._parts:
            return
        self._head = first[:head]
        self._parts.append(first[head:first.shape[0] - foot])

    def _put(self, rows: np.ndarray) -> int:
        if self.down:
            self._parts.append(rows)
        else:
            self._parts.insert(0, rows)
        return len(rows)

    def image(self) -> np.ndarray | None:
        """拼好的长图：顶上的固定栏一份 + 滚过的全部内容。底栏（输入框、按钮条）不要。"""
        if self._last is None:
            return None
        if not self._parts:
            return self._last
        width = self._parts[0].shape[1]
        parts = [p for p in ([self._head] if self._head is not None and len(self._head) else []) + self._parts
                 if p.shape[1] == width]
        return np.vstack(parts)
