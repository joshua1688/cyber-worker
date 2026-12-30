"""长截图：一屏一屏滚着截，按相邻两张重叠的部分对齐，只接上新露出来的那一段，拼成一张长图。

评论区、聊天记录、搜索结果这类一屏看不完、控件里又读不到字的内容靠它：程序自己滚完拼好，再一次认字。
这里只管拼图（纯计算），滚动和认字在调用方。
"""

from __future__ import annotations

import cv2
import numpy as np

SAME_ROW = 1.5  # 两张图同一行的灰度平均差在这以内算没变（标题栏、输入框这类不跟着滚的）
RIM, BAR_MIN = 6, 24  # 窗口最外面这么多行是边框；后面至少这么多行没变才算固定栏
STEPS = 8  # 贴边那条找不到时最多往里挪几次（每次半条）
BANDS = (96, 48, 24)  # 拿上一张贴边的这么高一条去下一张里找
FLAT = 4.0  # 这条的灰度起伏比这还小就是空白，认不出位置，换一条
MATCH = 0.92  # 找到的位置要这么像才算数
EXPECT_NEAR = 8  # 按滚的距离估的位置，前后这么多行都核对一下
ROW_NEAR = 3.0  # 核对重叠时一行差这么多以内算对上：照片每次重画明暗会差一两个色阶，错开一行的差得多
ODD_ROWS = 0.25  # 重叠的那一段里对不上的行超过这个比例，就不是这个位置（动图、光标会让少数行对不上）
ODD_LOOSE = 0.6  # 重叠里在播视频时最多容这么多行对不上，还要像下面这样明显是这个位置
NEAR, DIP = 4, 0.25  # 错开这么多行时对不上的要多出这么多，才算真位置（对着空白底色错几行也对得上，就不算）
CLEARLY = 0.03  # 两个位置对不上的行差得比这少，就分不出哪个对
MIN_NEW = 8  # 新露出来的不到这么多行，算没滚动
PANE_PAD = 4  # 找到的滚动那一栏左右各多留几列
PANE_MIN = 0.2  # 在变的那几列至少占这么宽才算是滚动的那一栏


def gray(frame: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32) if frame.ndim == 3 else frame.astype(np.float32)


def fixed_edges(a: np.ndarray, b: np.ndarray) -> tuple[int, int]:
    """两张图顶上、底下各有多少行一模一样（不跟着滚的标题栏、底栏）。整张都一样返回 (高, 0)。"""
    same = np.abs(a - b).mean(axis=1) <= SAME_ROW
    if same.all():
        return len(same), 0
    return _fixed(same), _fixed(same[::-1])


def _fixed(same: np.ndarray) -> int:
    """从边上数起有多少行没变。窗口最外面几行是半透明的边，明暗跟着背后的画面变：紧接着一大截没变的，它也算没变。"""
    if not same[:RIM].all() and same[RIM:RIM + BAR_MIN].all():
        same = same.copy()
        same[:RIM] = True
    return len(same) if same.all() else int(np.argmin(same))


def _odd_rows(prev: np.ndarray, new: np.ndarray, shift: int, down: bool) -> float:
    """按滚了 shift 行来对，两张重叠的那一段里有多少比例的行对不上。只看一条会认错（界面上一样的条很多），要看整段。"""
    keep = len(prev) - shift
    if keep <= 0:
        return 1.0
    a, b = (prev[shift:], new[:keep]) if down else (prev[:keep], new[shift:])
    return float((np.abs(a - b).mean(axis=1) > ROW_NEAR).mean())


def scrolled(prev: np.ndarray, new: np.ndarray, down: bool, usual: int | None = None,
             expect: int | None = None) -> tuple[int, bool] | None:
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
        for step in range(STEPS):  # 贴边的那条是空白、或正在播（视频、动图，哪都找不到）：往里挪一点再找
            start = edge - step * band // 2 if down else edge + step * band // 2
            if start < 0 or start + band > height:
                break
            strip = prev[start:start + band]
            if strip.std() < FLAT:
                continue
            found = cv2.matchTemplate(new, strip, cv2.TM_CCOEFF_NORMED)[:, 0]
            got = {int(start - y if down else y - start) for y in np.flatnonzero(found >= MATCH)}
            shifts |= got
            if got:
                break
    if expect is not None:  # 知道自己滚了多少（滚的距离 × 量出来的每点几像素）：重叠处字少、按图样搜不到时也在那附近核对
        shifts |= set(range(max(0, expect - EXPECT_NEAR), expect + EXPECT_NEAR + 1))
        usual = expect
    scored = sorted((_odd_rows(prev, new, x, down), x) for x in shifts if x >= 0)
    if scored and scored[0][0] > ODD_ROWS:  # 重叠里有在播的视频、动图：对不上的行多，但真位置比错开几行明显好得多
        odd, x = scored[0]
        near = [_odd_rows(prev, new, x + d, down) for d in (-NEAR, NEAR) if x + d >= 0]
        if odd > ODD_LOOSE or not near or min(near) - odd < DIP:
            return _by_expect(prev, new, down, expect)
        scored = [s for s in scored if s[0] <= odd + CLEARLY]
    if not scored:
        return _by_expect(prev, new, down, expect)
    best = [x for odd, x in scored if odd <= scored[0][0] + CLEARLY]
    if len(best) == 1:
        return best[0], True
    return (min(best, key=lambda x: abs(x - usual)) if usual else max(best)), False


def _by_expect(prev: np.ndarray, new: np.ndarray, down: bool, expect: int | None) -> tuple[int, bool] | None:
    """最后的办法：知道滚了多少，重叠处却整段对不上（重叠的那截是一段视频，滚的时候它在加载、换了样子）。
    每行只看大部分像素（中位数）：视频只占一行的一小段，其余的对上了就算对上；拿不准地接上（unsure）。"""
    if expect is None:
        return None
    rows = []
    for x in range(max(0, expect - EXPECT_NEAR), expect + EXPECT_NEAR + 1):
        keep = len(prev) - x
        if keep <= 0:
            continue
        a, b = (prev[x:], new[:keep]) if down else (prev[:keep], new[x:])
        rows.append((float((np.median(np.abs(a - b), axis=1) > ROW_NEAR).mean()), abs(x - expect), x))
    if not rows:
        return None
    odd, _, x = min(rows)
    return (x, False) if odd <= ODD_ROWS else None


def moving_columns(a: np.ndarray, b: np.ndarray) -> tuple[int, int] | None:
    """两张图里在动的是哪几列（左右边界）：窗口里只有一栏在滚（左边导航不动）时只拼这一栏，不然整行对不上。"""
    col = np.abs(a - b).mean(axis=0)
    moving = np.flatnonzero(col > SAME_ROW)
    if not len(moving) or moving[-1] - moving[0] < a.shape[1] * PANE_MIN:  # 只有一小块在变（动图、光标）：不是在滚
        return None
    rows = np.flatnonzero(np.abs(a - b).mean(axis=1) > SAME_ROW)
    body = slice(int(rows[0]), int(rows[-1]) + 1) if len(rows) else slice(None)
    blank = (a[body].std(axis=0) < FLAT) & (b[body].std(axis=0) < FLAT)
    x0, x1 = int(moving[0]), int(moving[-1]) + 1
    while x0 > 0 and blank[x0 - 1]:  # 两边空着的也是这一栏：这一屏都是短消息，后面的长消息、居中的时间会用到那里
        x0 -= 1
    while x1 < a.shape[1] and blank[x1]:
        x1 += 1
    return max(0, x0 - PANE_PAD), min(a.shape[1], x1 + PANE_PAD)


class Long:
    """攒起来的长图。add 一张一张喂，返回这张带来了多少行新内容。"""

    def __init__(self, down: bool = True, whole: bool = False) -> None:
        """whole：给进来的已经只有在滚的那一栏了，不再找、不再裁。"""
        self.down, self.whole = down, whole
        self.gaps = 0  # 有几处没对上（中间可能漏了或重了一小段）
        self.unsure = 0  # 有几处内容重复、接的位置拿不准（条数可能不准）
        self._shifts: list[int] = []  # 拿得准的那几次各滚了多少：滚动量平时差不多，拿不准时照它来
        self._last: np.ndarray | None = None
        self._head: np.ndarray | None = None  # 顶上不动的那一条，只留一份
        self._parts: list[np.ndarray] = []
        self._edge = 0  # 拼好的内容接到了上一张截图的第几行：空白行会让每次量出的顶栏、底栏差几行，按它接才不重不漏
        self.shift: int | None = None  # 上一张比再上一张滚过去多少行（像素）；没对上是 None
        self.body = 0  # 滚动的那块有多高（像素，去掉顶上、底下不动的栏）
        self.lost = False  # 上一张没对上、没收
        self.fresh: np.ndarray | None = None  # 上一张新露出来的那一条
        self.span: tuple[int, int] | None = None  # 在滚的那一栏（列的范围）：左右不动的栏（导航、侧边栏）不拼进来

    def add(self, frame: np.ndarray, expect: int | None = None, force: bool = True) -> int:
        """expect：估计这次滚过去多少行（像素），对不上图样时在那附近核对。
        force=False：对不上就不收这一屏（lost 是 True），滚回去一点重截；True 是硬接上，记一处没接上。"""
        self.lost = False
        if self._last is None:
            self._last = frame
            return frame.shape[0]
        prev, self._last = self._last, frame
        self.shift, self.fresh = None, None
        if prev.shape != frame.shape:  # 窗口大小变了：没法对齐，整张接上
            self._start(prev, 0, 0)
            self.gaps += 1
            return self._put(frame)
        before, begun, known = prev, bool(self._parts), self.span
        a, b = gray(prev), gray(frame)
        if self.span is None and self.whole:
            self.span = (0, frame.shape[1])
        if self.span is None:
            self.span = moving_columns(a, b)
            if self.span is None:  # 哪一列都没变：没滚动
                return 0
        x0, x1 = self.span
        prev, frame, a, b = prev[:, x0:x1], frame[:, x0:x1], a[:, x0:x1], b[:, x0:x1]
        head, foot = fixed_edges(a, b)
        if head + foot + MIN_NEW >= frame.shape[0]:  # 整张几乎没变：没滚动
            return 0
        self._start(prev, head, foot)
        end = frame.shape[0] - foot
        self.body = end - head
        usual = int(np.median(self._shifts)) if self._shifts else None
        got = scrolled(a[head:end], b[head:end], self.down, usual, expect)
        body = frame[head:end]
        edge, self._edge = self._edge, end if self.down else head
        if got is None and not force:
            self.lost, self._last, self._edge, self.span = True, before, edge, known
            if not begun:
                self._parts, self._head = [], None
            return 0
        if got is None:
            self.gaps += 1
            return self._put(body)
        shift, sure = got
        self.shift = shift
        if sure:
            self._shifts.append(shift)
        else:
            self.unsure += 1
        if shift < MIN_NEW:
            self._edge = edge - shift if self.down else edge + shift
            return 0
        rows = frame[max(head, edge - shift):end] if self.down else frame[head:min(end, edge + shift)]
        return self._put(rows) if len(rows) else 0

    def _start(self, first: np.ndarray, head: int, foot: int) -> None:
        if self._parts:
            return
        self._head = first[:head]
        self._edge = first.shape[0] - foot if self.down else head
        self._parts.append(first[head:first.shape[0] - foot])

    def _put(self, rows: np.ndarray) -> int:
        self.fresh = rows
        if self.down:
            self._parts.append(rows)
        else:
            self._parts.insert(0, rows)
        return len(rows)

    @property
    def frame_width(self) -> int:
        """整张截图有多宽（像素，没裁成滚动那一栏之前）。"""
        return 0 if self._last is None else int(self._last.shape[1])

    @property
    def head_rows(self) -> int:
        """长图顶上那一条不动的栏有多高（像素）：内容从这一行开始。"""
        return 0 if self._head is None else len(self._head)

    def view_top(self) -> int:
        """最后一张截图的内容顶上，在长图内容里（不含顶栏）是第几行：往下读停在最后，往上读停在最前。"""
        if not self.down or not self._parts:
            return 0
        width = self._parts[0].shape[1]
        return max(0, sum(len(p) for p in self._parts if p.shape[1] == width) - self.body)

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
