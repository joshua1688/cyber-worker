"""控制步骤运行时要用的：条件怎么算、下一步走哪（分支、重复）、滚到底了没有。

步骤在工作流里是一串平的列表：分支里的步骤记着 inside（外层步骤的编号）和 other（在「否则」里），紧跟在外层后面。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import numpy as np

from cyber_worker.automation.locator.text import normalize
from cyber_worker.automation.schema import Condition, If, Repeat
from cyber_worker.automation.vision.detect import CHANGED_RATIO, changed_ratio
from cyber_worker.automation.vision.ocr import TextBox


def pattern(text: str) -> re.Pattern:
    """条件里的字 → 正则：空白不算，「展开 N 条回复」的 N 代表任意数字（和编辑器里数「现在画面上有几处」一样）。"""
    parts = re.sub(r"\s+", "", text).split("N")
    return re.compile(r"\d+".join(re.escape(normalize(p)) for p in parts))


def count(cond: Condition, boxes: Iterable[TextBox], scale: float) -> int:
    """画面上有几处符合条件的字。region 是窗口里的点坐标，boxes 是截图里的像素。"""
    want = pattern(cond.text)
    r = cond.region
    hits = 0
    for b in boxes:
        cx, cy = (b.x + b.w / 2) / scale, (b.y + b.h / 2) / scale
        if r is not None and not (r.x <= cx <= r.x + r.w and r.y <= cy <= r.y + r.h):
            continue
        if want.search(normalize(b.text)):
            hits += 1
    return hits


def holds(cond: Condition, boxes: Iterable[TextBox], scale: float) -> bool:
    return (count(cond, boxes, scale) > 0) == cond.has


def under(steps: Sequence, root: str) -> set[str]:
    """root 里面的全部步骤（分支里的分支也算）。"""
    parent = {s.id: s.inside for s in steps}
    out = set()
    for s in steps:
        up = s.inside
        while up is not None:
            if up == root:
                out.add(s.id)
                break
            up = parent.get(up)
    return out


def not_taken(steps: Sequence, root: str, took_then: bool) -> set[str]:
    """判断走了一边，另一边的步骤（连同它们里面的）都跳过。"""
    skip_other = took_then  # 条件成立：跳过「否则」里的；不成立：跳过「里面」的
    direct = [s.id for s in steps if s.inside == root and s.other == skip_other]
    out = set(direct)
    for sid in direct:
        out |= under(steps, sid)
    return out


def block_end(steps: Sequence, i: int) -> int:
    """第 i 步连同它里面的所有步骤，最后一步的下标。"""
    inner = under(steps, steps[i].id)
    return max((k for k, s in enumerate(steps) if s.id in inner), default=i)


# 平台在拦人：接着做只会更糟，停下来交给用户
_BLOCKED = re.compile(r"(?:操作|访问)(?:太|过于)?频繁|(?:完成|进行)(?:安全)?验证|安全验证|人机验证|滑动验证|拖动.{0,6}滑块")
BLOCKED_LINE = 24  # 提示都是短句；正文里提到这几个字的长句不算


TOP_BAR = 80.0  # 点：窗口最上面这一条是标签页、地址栏，别的标签页叫「安全验证」不算这一页被拦


def blocked(boxes: Iterable[TextBox], scale: float) -> str:
    """画面上有没有「操作太频繁」「安全验证」这类提示；返回那句话，没有是空的。"""
    return blocked_line(b.text for b in boxes if (b.y + b.h / 2) / scale >= TOP_BAR)


HELD_UP = "被网站拦住了"  # 步骤走完却停在这类提示上：交给助手时认这句话


def blocked_line(texts: Iterable[str]) -> str:
    return next((t.strip() for t in texts if len(t.strip()) <= BLOCKED_LINE and _BLOCKED.search(t)), "")


SAME_SPOT = 3.0  # 像素：同一行字前后两次认出来的位置差不到这么多，算没动
SAME_LINES = 0.9
FEW_LINES = 5
MOVING_PART = 0.2  # 画面上最多这么大一块在自己动（动图、视频、倒计时），其余没动也算没动


def still(before: np.ndarray, after: np.ndarray, read: Callable[[np.ndarray], list[TextBox]] | None = None) -> bool:
    """做完一遍，画面和做之前一样（滚到底了）。一小块在自己动时看字：几乎每行都还在原地才算。"""
    ratio = changed_ratio(before, after)
    if ratio <= CHANGED_RATIO:
        return True
    if read is None or ratio > MOVING_PART:
        return False
    a, b = read(before), read(after)
    return min(len(a), len(b)) >= FEW_LINES and _in_place(a, b) and _in_place(b, a)


def _in_place(lines: list[TextBox], others: list[TextBox]) -> bool:
    def stays(t: TextBox) -> bool:
        return any(o.text == t.text and abs(o.x - t.x) <= SAME_SPOT and abs(o.y - t.y) <= SAME_SPOT for o in others)
    return sum(map(stays, lines)) >= len(lines) * SAME_LINES


@dataclass
class Loop:
    """正在做的一个「重复」。"""

    step: Repeat
    start: int
    end: int
    began: float
    rounds: int = 0  # 已经做完几遍
    shot: np.ndarray | None = field(default=None, repr=False)  # 这一遍开始前的画面


class Walk:
    """按顺序走步骤：跳过没走的分支；走完「重复」里最后一步就回到它的开头。"""

    def __init__(self, steps: Sequence) -> None:
        self.steps = steps
        self.at = 0
        self.skip: set[str] = set()
        self.loops: list[Loop] = []  # 从外到里

    def next(self):
        while True:
            loop = self.loops[-1] if self.loops else None
            if loop is not None and self.at > loop.end:
                loop.rounds += 1
                self.at = loop.start
                self.skip -= under(self.steps, loop.step.id)  # 每一遍重新判断走哪边
            if self.at >= len(self.steps):
                return None
            step = self.steps[self.at]
            self.at += 1
            if step.id not in self.skip:
                return step

    def branch(self, step: If, took_then: bool) -> None:
        self.skip |= not_taken(self.steps, step.id, took_then)

    def loop(self, step: Repeat, now: float) -> Loop:
        """走到「重复」这一步：第一次来就开始记，做完一遍回来还是原来那个。"""
        if self.loops and self.loops[-1].step.id == step.id:
            return self.loops[-1]
        start = self.at - 1
        self.loops.append(Loop(step, start, block_end(self.steps, start), now))
        return self.loops[-1]

    def leave(self) -> None:
        """这个「重复」该停了：接着做它后面的步骤。"""
        self.at = self.loops.pop().end + 1


def sends_in_loop(steps: Sequence) -> str:
    """「重复」里面第一个会发送的步骤的编号，没有是空的。"""
    for r in steps:
        if isinstance(r, Repeat):
            inner = under(steps, r.id)
            for s in steps:
                if s.id in inner and getattr(s, "sends", False):
                    return s.id
    return ""


def _key(block) -> tuple[str | None, str]:
    """同一段字两次认出来，空格、标点的全角半角常常不一样：比的时候不看这些。"""
    return block.who, re.sub(r"[\W_]+", "", normalize(block.text)) or block.text


def unseen(old: Sequence, new: Sequence) -> tuple[list, bool]:
    """边滚边读，新的一屏和读过的有一截重叠：返回这一屏里没读过的、它们是不是该排在最前面（往上翻的）。"""
    a, b = [_key(x) for x in old], [_key(x) for x in new]
    m = SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    joins = (m.a + m.size == len(a) and m.b == 0) or (m.a == 0 and m.b + m.size == len(b))
    if m.size < min(2, len(a), len(b)) and not (m.size and joins):  # 中间碰巧有一句一样的不算重叠
        return list(new), False
    if m.a == 0 and m.b > 0:
        return list(new[:m.b]), True
    return list(new[m.b + m.size:]), False
