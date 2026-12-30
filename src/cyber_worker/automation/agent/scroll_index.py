"""滚着读过的内容各在哪（scroll index，类似虚拟列表的位置表）：读全部时记下每一条在整段内容里的位置、现在画面停在哪，
之后要回到某一条（给它点赞、评论、再看一眼）就按距离一下滚过去，不用一屏屏找。

位置是「内容坐标」：从读的起点那一屏的内容顶上算，往下为正。截长图读的单位是截图像素，读控件的单位是点；
`per_point` 说滚 1 点内容走多少个这个单位（读的时候量出来的），换成滚动距离时用。
内容会变（新的帖子顶上来、加载出更多），所以跳过去以后一定要核对：截长图读的拿当前画面去长图里认出实际停在哪，
控件读的看那一条的控件是不是真在画面上。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

import cv2
import numpy as np

LAND_AT = 0.25  # 跳过去时把那一条放在看得见的这个高度（从上往下的比例）：上面留一点，下面的按钮也露出来
BAND = 0.3  # 认停在哪时，拿当前画面中间这么高的一条去长图里找
MATCH = 0.85  # 找到的位置要这么像才算数
_PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)


def normalize(text: str) -> str:
    """比字用：全半角统一、大小写不分、去掉空格和标点。"""
    return _PUNCT.sub("", unicodedata.normalize("NFKC", text).casefold())


@dataclass
class Placed:
    text: str
    top: float  # 在内容里的位置（内容坐标）
    height: float
    ref: str | None = None  # 读控件时它的编号：控件还在就直接滚到它


@dataclass
class ScrollIndex:
    program: str
    items: list[Placed]
    view: float  # 现在画面顶上在内容里的位置
    height: float  # 看得见的那块多高
    per_point: float = 1.0  # 滚 1 点内容走多少（内容坐标的单位）
    target: str | None = None  # 读的是哪一块（read_all 的 target）
    head: int = 0  # 截长图读的：内容区在截图里从第几行开始（顶上不动的栏）
    long: np.ndarray | None = field(default=None, repr=False)  # 截长图读的：拼好的内容（灰度，不含顶栏）
    pane: tuple[float, float] | None = None  # 截长图读的：只读了窗口的哪一栏（占窗口宽的几分之几）
    span: tuple[int, int] | None = None  # 截长图读的：在滚的那一栏是截图的哪几列

    def find(self, words: str) -> list[int]:
        """这几个字是哪几条：每条都包含这几个字的（去掉空格、标点比）；一条也没有就找字重合最多的（认字有错字）。"""
        want = normalize(words)
        if not want:
            return []
        hits = [i for i, p in enumerate(self.items) if want in normalize(p.text)]
        if hits:
            return hits
        scored = [(overlap(want, t), similar(want, t), i) for i, p in enumerate(self.items) for t in [normalize(p.text)]]
        best = max(((o, r) for o, r, _ in scored), default=(0.0, 0.0))
        return [i for o, r, i in scored if o >= 0.6 and (o, r) == best]  # 一样多就看整体更像哪条

    def distance(self, i: int) -> float:
        """滚多少点能让第 i 条停在看得见的 LAND_AT 处：正数往下滚，负数往上。"""
        goal = self.items[i].top - self.height * LAND_AT
        return (goal - self.view) / (self.per_point or 1.0)

    def on_screen(self, i: int) -> bool:
        p = self.items[i]
        return self.view <= p.top and p.top + min(p.height, self.height * 0.5) <= self.view + self.height

    def locate(self, frame_gray: np.ndarray) -> float | None:
        """当前画面（灰度，整张截图）停在长图的哪：拿内容区中间一条去长图里找。找不到（内容变了）是 None。"""
        if self.long is None:
            return None
        if self.pane is not None:
            w = frame_gray.shape[1]
            frame_gray = frame_gray[:, round(self.pane[0] * w):round(self.pane[1] * w)]
        if self.span is not None:
            frame_gray = frame_gray[:, self.span[0]:self.span[1]]
        body = frame_gray[self.head:self.head + int(self.height)]
        if len(body) < 20 or body.shape[1] != self.long.shape[1]:
            return None
        band = max(10, int(len(body) * BAND))
        start = (len(body) - band) // 2
        strip = body[start:start + band]
        if strip.std() < 4 or band >= len(self.long):
            return None
        found = cv2.matchTemplate(self.long, strip, cv2.TM_CCOEFF_NORMED)[:, 0]
        y = int(np.argmax(found))
        if found[y] < MATCH:
            return None
        return float(y - start)


def overlap(a: str, b: str) -> float:
    """a 里有多少比例的字按顺序出现在 b 里（认字错一两个字也认得出是哪条）。"""
    if not a or not b:
        return 0.0
    from difflib import SequenceMatcher
    m = SequenceMatcher(None, a, b, autojunk=False)
    return sum(block.size for block in m.get_matching_blocks()) / len(a)


def similar(a: str, b: str) -> float:
    from difflib import SequenceMatcher
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def screen_shift(before: dict[str, float], after: dict[str, float]) -> float | None:
    """读控件时这一下滚了多少（点）：两屏都在的控件，前后的 y 差的中位数。没有共同的控件是 None（滚过头了）。"""
    both = [before[r] - after[r] for r in before.keys() & after.keys()]
    if not both:
        return None
    both.sort()
    return both[len(both) // 2]
