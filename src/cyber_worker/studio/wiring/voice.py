"""代聊的人发来语音：让监控去点开听。听不了的说清楚：要用户点头的在聊天里问一次，一时没听成的过一会儿重读。"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from cyber_worker.engine.monitor import MonitorLoop
from cyber_worker.engine.ports.monitor import MonitorSpec, VoiceUnheard
from cyber_worker.engine.wingman import WingmanBook

RETRIES = 2  # 同几条语音没听成最多再试几次


class Ears:
    def __init__(self, monitor: MonitorLoop, book: WingmanBook, live: Any, shelf: Any,
                 again: Callable[[str], None]) -> None:
        """again(监控的键)：忘掉读到哪了，尽快从头看一遍（她还没得到回复的话会重新写）。"""
        self.monitor, self.book, self.live, self.shelf, self.again = monitor, book, live, shelf, again
        self._tried: dict[tuple[str, tuple[int, ...]], int] = {}
        self._refused: set[str] = set()  # 用户说了不用的

    def hear(self, spec: MonitorSpec, lengths: tuple[int, ...], who: str) -> list[str]:
        person = self.book.get(who)
        try:
            got = self.monitor.hear(spec, lengths, bool(person and person.aloud))
        except VoiceUnheard as e:
            self._unheard(e, spec, lengths, who)
            raise
        self._tried.pop((spec.key, lengths), None)
        return got

    def _unheard(self, e: VoiceUnheard, spec: MonitorSpec, lengths: tuple[int, ...], who: str) -> None:
        if e.need == "model":
            def fetch() -> str:
                self.shelf.start(("speech",))
                return "在下了，进度在 设置 › 功能组件 里；下好以后她再发语音我就听得懂了"
            self._ask("voice:model", f"「{who}」发来了语音，要先下载语音识别（约 250 MB）才听得懂。下载吗？",
                      "下载", "下好以后她发的语音都会自动转成文字", fetch)
        elif e.need == "aloud":
            def allow() -> str:
                self.book.update(who, aloud=True)
                self.again(spec.key)
                return f"好，「{who}」发来的语音我会点开听"
            self._ask(f"voice:aloud:{who}", f"「{who}」发来了语音。这段聊天开在电脑上，我点开听的时候会从喇叭放出来。要听吗？",
                      "听", "以后她发来的语音都点开听，再按内容回", allow)
        else:
            tried = self._tried[(spec.key, lengths)] = self._tried.get((spec.key, lengths), 0) + 1
            if tried <= RETRIES:
                self.again(spec.key)

    def _ask(self, key: str, question: str, yes: str, detail: str, do: Callable[[], str]) -> None:
        if key in self._refused:
            return

        def picked(i: int) -> str:
            if i == 0:
                return do()
            self._refused.add(key)
            return "好，那她的语音我先不听，写回复时会当作没听到"
        self.live.ask_aside(key, question, [{"title": yes, "detail": detail},
                                            {"title": "不用", "detail": "语音留给你自己听"}], picked)
