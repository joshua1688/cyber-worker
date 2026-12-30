"""语音对话的一轮回答：模型边写边切成短句，写好一句合成一句，不等整段。

模型先写「说」（直接回答）或「办」（要动手：先应一句，再写要做什么），格式见 prompts/spoken.md。
每一轮带一个 stop：被打断就置位，模型的请求断开、没合成的不再合成，后面不会冒出旧话。
"""
from __future__ import annotations

import queue
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cyber_worker.engine.chat import claims_work
from cyber_worker.engine.ports.llm import (
    LLM,
    LLMCancelled,
    LLMError,
    LLMTooLong,
    LLMUnavailable,
    Message,
    cancel_on,
    keep_prompt,
    stream_to,
)

PROMPT = Path(__file__).parent / "prompts" / "spoken.md"
OWED = Path(__file__).parent / "prompts" / "spoken_owed.md"
SAY, DO = "说", "办"
CUT_IN = "你刚才说到一半，用户开口插话，你已经不说了。他只是叫你别说、别讲的话，这个已经做到了。"
Speak = Callable[[str], Iterable[bytes]]  # 一句话 → 边合成边给的一块块声音
FIRST_MIN = 5    # 字：第一句够这么长就在逗号处断开先念；再短，后一句还没合成好就念完了
TURNS = 6        # 带上最近几轮对话
SECONDS = 20.0   # 模型写这么久还没写完就停
_END = re.compile(r"[。！？!?；;…\n]+[」』”\"）)]*")
_PAUSE = re.compile(r"[，,、：:](?!\d)")


@dataclass(frozen=True)
class Part:
    """念的一句的一小块（text 只写在这句的第一块上），或者最后交给干活那边的一件事（intent）。"""
    text: str = ""
    sound: bytes = b""
    intent: str = ""


class Clauses:
    """把陆续写出来的字切成一句句能念的。第一句可以在逗号处断开，早点出声。"""

    def __init__(self) -> None:
        self._rest, self._started = "", False

    def feed(self, text: str) -> list[str]:
        self._rest += text
        out = []
        while (cut := self._cut()) > 0:
            piece, self._rest = self._rest[:cut].strip(), self._rest[cut:]
            if piece:
                out.append(piece)
                self._started = True
        return out

    def _cut(self) -> int:
        end = _END.search(self._rest)
        at = end.end() if end and end.end() < len(self._rest) else 0  # 标点后面有字了才断：引号、第二个叹号可能还没写出来
        if self._started:
            return at
        for m in _PAUSE.finditer(self._rest):
            if m.end() >= FIRST_MIN and m.end() < len(self._rest):
                return min(at, m.end()) if at else m.end()
        return at

    def close(self) -> list[str]:
        last, self._rest = self._rest.strip(), ""
        return [last] if last else []


class Script:
    """读模型写的「说|…」「办|…|…」：feed 交出这次能念的几句；close 以后 intent 是要做的事（空 = 只是说话）。"""

    def __init__(self, said: str) -> None:
        self._said, self._head, self._kind = said, "", ""
        self._clauses, self._intent, self._handed = Clauses(), "", False
        self.answer = ""
        self.intent = ""

    def feed(self, text: str) -> list[str]:
        if not self._kind:
            self._head += text
            head = self._head.lstrip()
            if "|" not in head.replace("｜", "|"):
                return []
            kind, text = head.replace("｜", "|").split("|", 1)
            self._kind = kind.strip() if kind.strip() in (SAY, DO) else "?"
        if self._kind == "?":
            return []
        if self._kind == DO:
            text = text.replace("｜", "|")
            if self._handed:
                self._intent += text
                return []
            if "|" in text:
                text, self._intent = text.split("|", 1)
                self._handed = True
                self.answer += text
                return [*self._clauses.feed(text), *self._clauses.close()]
        self.answer += text
        return self._clauses.feed(text)

    def close(self, busy: bool) -> list[str]:
        """写完了。没照格式写的不念，把用户的原话交给干活那边判断；手上没活却说自己在做的，也真去做。"""
        if self._kind == SAY:
            if not busy and claims_work(self.answer):
                self.intent = self._said
        else:
            self.intent = " ".join(self._intent.split()) or self._said
        return self._clauses.close()


def messages(said: str, history: tuple[tuple[str, str], ...], persona: str, busy: str, cut_in: bool = False) -> list[Message]:
    """不变的（规则、个性）放系统提示词，会变的（现在几点、在做什么）放最后。"""
    now = datetime.now()
    system = PROMPT.read_text(encoding="utf-8").strip() + (f"\n\n## 你的个性\n{persona.strip()}" if persona.strip() else "")
    lines = [*(f"用户：{q}\n你：{a}" for q, a in history[-TURNS:])]
    if lines:
        lines.insert(0, "刚才的对话：")
    lines += [CUT_IN] if cut_in else []
    lines += [f"正在做的事：{busy or '（没有）'}", f"现在：{now:%Y-%m-%d} 星期{'一二三四五六日'[now.weekday()]} {now:%H:%M}",
              f"用户说：{said}"]
    return [Message("system", system), Message("user", "\n".join(lines))]


def owed(llm: LLM, said: str, answer: str, busy: str, cut_in: bool = False) -> bool:
    """只在嘴上回了、其实要真去做的吗。模型写第一个字时还没想清楚，会把「别找了」当闲聊应一声；看着自己的回答再判断就准得多。
    问不成当不是。"""
    try:
        got = llm.chat([Message("system", OWED.read_text(encoding="utf-8").strip()),
                        Message("user", "\n".join([*([CUT_IN] if cut_in else []), f"正在做的事：{busy or '（没有）'}",
                                                   f"用户说：{said}", f"助手回：{answer}"]))],
                       max_tokens=2, temperature=0, max_seconds=SECONDS)
    except LLMCancelled:
        raise
    except (LLMError, LLMTooLong, LLMUnavailable):
        return False
    return got.strip().startswith("是")


def reply(llm: LLM, speak: Speak, said: str, stop: threading.Event,
          history: tuple[tuple[str, str], ...] = (), persona: str = "", busy: str = "",
          cut_in: bool = False) -> Iterator[Part]:
    """回这一句：写好一句就合成一句，声音出来一块交一块；要动手的，最后一份是 intent。模型出错照原样抛，被打断就没有下文。
    speak(一句) → 一块块声音；没什么可念是空的，那句只有字。cut_in：这句是打断你插进来的。"""
    ready: queue.Queue[str | BaseException | None] = queue.Queue()
    script = Script(said)

    def write() -> None:
        got: list[str] = []

        def on_text(text: str) -> None:
            got.append(text)
            for clause in script.feed(text):
                ready.put(clause)
        try:
            with cancel_on(stop), stream_to(on_text), keep_prompt():
                whole = llm.chat(messages(said, history, persona, busy, cut_in), temperature=0.3, max_seconds=SECONDS)
            if not got:  # 这个服务不会边写边给：整段一起切
                on_text(whole)
            for clause in script.close(bool(busy)):
                ready.put(clause)
            if not script.intent and script.answer.strip():  # 要念的都交出去了，核对不耽误出声
                with cancel_on(stop):
                    script.intent = said if owed(llm, said, script.answer, busy, cut_in) else ""
            ready.put(None)
        except BaseException as e:  # noqa: BLE001 —— 换到念的那条线程上抛
            ready.put(e)

    threading.Thread(target=write, daemon=True, name="spoken-reply").start()
    while (clause := ready.get()) is not None:
        if stop.is_set() or isinstance(clause, LLMCancelled):
            return
        if isinstance(clause, BaseException):
            raise clause
        text = clause
        for sound in speak(clause):
            if stop.is_set():
                return
            yield Part(text, sound)
            text = ""
        if stop.is_set():
            return
        if text:
            yield Part(text)
    if script.intent and not stop.is_set():
        yield Part(intent=script.intent)
