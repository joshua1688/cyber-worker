"""聊天软件里的提问哪些还等着答（stale callback guard）：按钮带着自己属于哪一问的编号，点的时候那一问已经过去了
（在电脑上答过、那件事做完了），就告诉用户，不把一个光秃秃的「1」当成新说的一句话去另派帮手。"""
from __future__ import annotations

import time
from dataclasses import dataclass, replace

from cyber_worker.engine import choice
from cyber_worker.engine.ports.notify import Notice

KEEP = 60        # 记着最近这么多问
TYPED_FOR = 1800  # 手打的「1」：只对得上这么久以内的最后一问（秒）
ASIDE = "aside"  # 顺口问的：不属于哪件事
_NAME = 24


@dataclass
class _Ask:
    owner: str       # 哪件事问的（run_id），或者哪个会话里总管问的
    question: str
    at: float
    open: bool = True
    ended: bool = False  # 那件事整个结束了


class OpenAsks:
    def __init__(self) -> None:
        self._asks: dict[str, _Ask] = {}
        self._n, self._boot = 0, format(int(time.time()), "x")  # 重启后编号不和以前的撞上
        self.last = ""  # 最近一问；后来又发了别的结果、又说了别的话就清掉

    def stamp(self, notice: Notice, owner: str, question: str) -> Notice:
        """发出去之前给按钮记上这一问的编号；同一件事以前问的就过去了。"""
        if not notice.buttons:
            return notice
        self.close(owner)
        self._n += 1
        key = f"{self._boot}{self._n}"
        self._asks[key] = _Ask(owner, question.strip(), time.monotonic())
        while len(self._asks) > KEEP:
            self._asks.pop(next(iter(self._asks)))
        self.last = key
        return replace(notice, buttons=tuple(b if b.url else replace(b, ask=key) for b in notice.buttons))

    def close(self, owner: str, ended: bool = False) -> None:
        for a in self._asks.values():
            if a.owner == owner:
                a.open, a.ended = False, a.ended or ended
        if ended and not self.current():  # 做完了，结果跟着发出去：再打「1」说的多半是结果里的第 1 条
            self.last = ""

    def current(self) -> str:
        """最近一问还等着答就是它的编号，没有是空的。"""
        a = self._asks.get(self.last)
        return self.last if a is not None and a.open else ""

    def past(self, text: str, ask: str) -> str:
        """回的是已经过去的一问：回给用户的话；还等着答的、不是在选选项的是空的。"""
        if ask:
            a = self._asks.get(ask)
            if a is None:
                return "这个按钮是之前那一问的，已经过去了，不用再选。"
        else:
            a = self._asks.get(self.last)
            if a is None or not choice.by_number(text) or time.monotonic() - a.at > TYPED_FOR:
                return ""
        if a.open:
            return ""
        head = a.question.split("\n")[0]
        name = head if len(head) <= _NAME else head[:_NAME] + "…"
        return f"「{name}」这一问已经过去了，不用再选。" + (
            "那件事已经结束了。" if a.ended else "它在接着做，要你拿主意会再问你。")
