"""语音对话和助手之间：聊天记进同一份记录，要动手的交给帮手，帮手做完了、要问话了告诉它。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cyber_worker.engine.shown import for_user

if TYPE_CHECKING:
    from collections.abc import Callable

ON_SCREEN = "这个要在屏幕上点一下确认，嘴上说的不算数。"


class VoiceTurns:
    if TYPE_CHECKING:
        _history: list
        _persona: str
        _said_at: float
        _busy: Callable[[], list]
        _spawn: Callable[..., str]
        _spoke: Callable[..., str]
        say: Callable[..., tuple[str, bool | str]]
        spoken: str
        spoken_options: list
        transcript: Callable[[], list[dict]]

    def voice_history(self) -> tuple[tuple[str, str], ...]:
        return tuple(self._history)

    def voice_said(self, text: str, answer: str) -> None:
        """聊完的一来一回记进聊天，开着的页面都会画出来。"""
        self._spoke(text, answer, "answered")

    def voice_asked(self) -> dict | None:
        """有帮手在等你回答：它问的话和选项。"""
        run = next((w.run for w in self._busy() if w.run.status == "waiting"), None)
        return None if run is None else {"run": run.id, "text": for_user(run.note, strict=False), "options": list(run.options)}

    def voice_do(self, text: str, ack: str, intent: str, persona: str = "") -> str:
        """语音里说的要动手的事。返回要马上说出来的一句，没有是空的。"""
        asked = self.voice_asked()
        if asked and any(o.get("danger") for o in asked["options"]):  # 删除、付款、发送：听错一个字就回不了头
            return ON_SCREEN
        if not self._busy():
            self._spawn(text, persona, hunch=ack, intent=intent)
            return ""
        self.spoken, self.spoken_options = "", []
        _, how = self.say(text, persona)
        if how not in ("answered", "asked"):
            return ""
        return "，或者".join([self.spoken, *(str(o.get("title", "")) for o in self.spoken_options)]) if self.spoken else ""

    def voice_news(self, seen: set[str]) -> list[str]:
        """seen 以外新出的消息：做完的结果、正在问你的话。说过的记进 seen。"""
        out: list[str] = []
        entries: list[dict[str, Any]] = [e["run"] for e in self.transcript() if e.get("kind") == "run"]
        for run in entries:
            if run["id"] not in seen:
                seen.add(run["id"])
                if run.get("status") != "stopped" and (words := str(run.get("result") or run.get("error") or "").strip()):
                    out.append(words)
        if (asked := self.voice_asked()) and (key := f"{asked['run']}:{asked['text']}") not in seen:
            seen.add(key)
            titles = [str(o.get("title", "")) for o in asked["options"]]
            out.append(asked["text"] + ("" if not titles else " " + "，还是".join(titles) + "？"))
        return out
