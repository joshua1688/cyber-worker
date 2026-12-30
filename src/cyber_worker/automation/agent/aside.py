"""顺口问一句（deferred clarification）：后台整理时拿不准的事（比如一条经验要不要变成这一类软件共用的），
不堆到某个页面上等你去点，而是等手上没活、你一阵子没说话，在聊天里带几个选项问一句；你挑了（点或者打字）就照办。
一次只问一道，答了再问下一道。"""

from __future__ import annotations

import threading
from collections.abc import Callable

from cyber_worker.automation.agent.loop import HISTORY
from cyber_worker.engine import choice


class AsideQuestions:
    # 用到的 LiveRunner 的东西
    _lock: threading.Lock
    _history: list[tuple[str, str]]
    _transcript: list[dict]
    version: int
    _busy: Callable[[], list]
    _keep: Callable[..., str]
    _spoke: Callable[..., str]
    _background: Callable[..., None]
    _emit: Callable[..., None]
    _from_chat: bool

    def _aside_init(self) -> None:
        self._asides: list[dict] = []  # 排着等问的
        self._aside_open: dict | None = None  # 问出去了、还没回的那道
        self.on_aside: Callable[[dict], None] | None = None  # 问出去了：推给页面（工作室接上 hub）
        self.on_mention: Callable[[str, str, dict | None], None] | None = None  # 后台的事告诉你一声：推给页面

    def mention(self, text: str, action: dict | None = None) -> None:
        """后台的事告诉你一声（代聊的小结、要你拿主意的）：进聊天记录和最近的对话，不等你回。
        你最近在聊天软件里跟它说话的，也发到那里。action {command, title}：下面带一个按钮（只在电脑的页面上）。"""
        with self._lock:
            self._history = [*self._history, ("", text)][-HISTORY:]
            self.version += 1
        entry = self._keep({"kind": "reach", "text": text, **({"action": action} if action else {})})
        if self.on_mention is not None:
            self.on_mention(text, entry, action)
        self._emit("reach", text=text, sticker=None, to_chat=self._from_chat)

    def ask_aside(self, key: str, question: str, options: list[dict], on_pick: Callable[[int], str]) -> None:
        """排一道问题。on_pick(挑的第几项) 照办，回一句给你看的话。key 一样的只留最新的。"""
        with self._lock:
            if self._aside_open is not None and self._aside_open["key"] == key:
                return
            self._asides = [a for a in self._asides if a["key"] != key] + [
                {"key": key, "question": question, "options": options, "on_pick": on_pick}]
        self._background("aside", self._deliver_aside)

    def _deliver_aside(self) -> None:
        with self._lock:
            if self._aside_open is not None or not self._asides or self._busy():
                return
            a = self._aside_open = self._asides.pop(0)
            listed = "\n".join(f"{i}. {o['title']}" for i, o in enumerate(a["options"], 1))
            self._history = [*self._history, ("", f"{a['question']}\n{listed}")][-HISTORY:]
            self.version += 1
        shown = {"key": a["key"], "text": a["question"], "options": a["options"]}
        entry = self._keep({"kind": "aside", **shown})
        if self.on_aside is not None:
            self.on_aside({**shown, "entry": entry})
        self._emit("aside", text=a["question"], options=a["options"], to_chat=self._from_chat)  # 聊天软件里也问

    def _answer_aside(self, text: str) -> bool:
        """你回的是那道问题的某一项：照办，回一句。别的话不管（那道还留着，下次照样能回）。"""
        a = self._aside_open
        i = choice.pick(text, a["options"]) if a is not None else None
        if a is None or i is None:
            return False
        with self._lock:
            self._aside_open = None
            for e in self._transcript:  # 刷新后这道画成答过的
                if e.get("kind") == "aside" and e.get("key") == a["key"] and "picked" not in e:
                    e["picked"] = i
        reply = a["on_pick"](i) or "好"
        self._spoke(text, reply, "answered")
        self._background("aside", self._deliver_aside)
        return True
