"""截长图读内容时：只读在滚的那一栏、时间标签和正文分开认、从新的那一头读起。

只看画面怎么排、怎么动，不认是哪个程序：聊天（时间标签单独占一行、新的在下面）和动态（时间写在每一条里、
新的在上面）都走这里。"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime

import numpy as np

from cyber_worker.automation.agent.base import Driver, LiveError
from cyber_worker.automation.agent.timebound import is_label, label_time


def pane_of(driver: Driver, ref: str | None) -> tuple[float, float] | None:
    """滚轮落在窗口的哪一栏（左右边界，占窗口宽的几分之几）。只有一栏、分不出来是 None。"""
    at = getattr(driver, "scroll_pane", None)
    try:
        return at(ref) if at is not None else None
    except LiveError:
        return None


def crop(frame: np.ndarray, pane: tuple[float, float] | None) -> np.ndarray:
    """只留那一栏：会话列表、成员名单里的字和日期不是这段内容。"""
    if pane is None:
        return frame
    w = frame.shape[1]
    return frame[:, round(pane[0] * w):round(pane[1] * w)]


class LabelStyle:
    """时间写在哪：单独占一行的时间标签（聊天），还是跟在每一条后面（动态、评论）。读到多少认多少，认准了就不变。
    有时间标签的，边界只认标签：消息里说的「昨天」「10/25」不是时间。"""

    def __init__(self, *marks) -> None:
        self.marks = [m for m in marks if hasattr(m, "labels")]
        self.chat = False
        self._sure = False

    def see(self, entries: list[dict]) -> None:
        if self._sure or not entries:
            return
        labels = any(e.get("label") for e in entries)
        timed = any(e.get("time") and not e.get("label") for e in entries)
        self._sure = labels or timed
        self.chat = labels or (not timed and any(e.get("who") for e in entries))
        for m in self.marks:
            m.labels = self.chat


PACE_FROM = 25  # 滚了这么多屏以后才估还要多久
PACE_SLACK = 2.0  # 夜里说话少，白天估出来的偏多：超出上限这么多倍才算翻不到
BY_DATE = ("这段聊天太多，照这个速度还要滚大约 {left} 屏才翻得到，先停在这里。很多聊天软件自己能按日期找记录（「聊天记录」"
           "「查找聊天记录」「消息记录」这类入口，里面有日期或日历）：有就从那里跳到要的那天，再用 read_all 写同样的范围读。"
           "入口多半在输入框上面那排小图标里（常是时钟、带线条的气泡），或者右上角「…」打开的菜单里；图标没写字，"
           "用 click_look 写清它长什么样，别一个个试着点。没有或者打不开，就照实说只读到了哪里")


class Pace:
    """按时间往上读聊天：看翻过的时间标签估还要滚多少屏，翻不到就早点停，不白滚几分钟。"""

    def __init__(self, cutoff: datetime, now: datetime, most: int) -> None:
        self.cutoff, self.now, self.most = cutoff, now, most
        self.newest: datetime | None = None
        self.oldest: datetime | None = None

    def left(self, text: str, screens: int) -> int | None:
        """翻不到（远远超过上限）时返回大约还要多少屏；翻得到、还说不准是 None。"""
        for line in text.splitlines():
            t = label_time(line, self.now)
            if t is not None:
                self.oldest = min(t, self.oldest or t)
                self.newest = max(t, self.newest or t)
        if screens < PACE_FROM or self.oldest is None or self.newest is None or self.oldest >= self.newest:
            return None
        need = (self.oldest - self.cutoff) / (self.newest - self.oldest) * screens
        return round(need) if need > self.most * PACE_SLACK else None


def stretched(driver: Driver):
    """读长内容时把窗口临时拉高（一屏看得到更多，少滚几次），读完放回原样。驱动不会就照原样读。"""
    tall = getattr(driver, "stretched", None)
    return tall() if tall is not None else nullcontext()


def entry_of(got: tuple) -> dict:
    """认出来的一条（字, y, 高[, 图[, 这一条的信息]]）→ 这一条的信息。"""
    return got[4] if len(got) > 4 else {"text": got[0]}


def give_times(items: list[dict]) -> list[dict]:
    """时间标签下面的每一条都算在它的时间里；标签自己不是一条内容，去掉。"""
    out, now = [], ""
    for it in items:
        if it.get("label"):
            now = str(it.get("text") or "")
            continue
        out.append({**it, "time": it.get("time") or now})
    return out


def label_lines(lines: list[str]) -> list[str]:
    return [t for t in lines if is_label(t)]
