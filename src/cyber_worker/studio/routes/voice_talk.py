"""语音对话的连接：页面一直送麦克风的声音，这边一直回字和声音。同一时间只有一处在对话，新开的接过去。

页面 → 这边：二进制 = 16 kHz 16 位单声道；JSON：{"persona"}（第一条）、{"played", "turn"}（放到第几秒）。
这边 → 页面：二进制 = 4 字节轮次（小端）+ 16 位单声道；JSON：type 是 ready / hearing / heard / thinking / say / answered /
listening / duck / stop / news / over。
"""
from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from typing import Any

import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from cyber_worker.automation.talk.session import RATE, TalkSession
from cyber_worker.engine import spoken
from cyber_worker.engine.ports.talk import Conversation, Emit
from cyber_worker.engine.ports.tts import Line
from cyber_worker.engine.read_aloud import by_words, script
from cyber_worker.studio.routes.settings import voice_now

router = APIRouter(prefix="/api/voice")
NEWS_EVERY = 0.5   # 秒：隔多久看一次干活那边有没有新消息
FRAME_MAX = 64_000  # 字节：一条最多两秒的声音，再大不是正常的页面
MISSING = "先到 设置 › 功能组件 里下载「{}」，下载好就能语音对话"


def lacking(st: Any) -> str:
    """现在还不能对话的话，差什么；能对话是空的。"""
    if st.app.llm is None:
        return "还没有接上模型：到 设置 › 模型服务 里选一个"
    missing = [name for name, service in (("语音识别", st.live.speech), ("语音播报", st.voice))
               if service is None or not service.available()]
    return MISSING.format("」和「".join(missing)) if missing else ""


def speaker(st: Any, stop: threading.Event) -> Callable[[str], Iterator[bytes]]:
    """一轮话怎么念。整轮用第一句的语气：每种语气是另一套音色，一句换一种像换了人。免打扰时不出声，只有字。"""
    preset = ""

    def speak(text: str) -> Iterator[bytes]:
        nonlocal preset
        pieces = by_words(text)
        if not pieces or st.app.quiet.active():
            return
        for line in script(pieces, voice_now(st)):
            preset = preset or line.preset
            words = line.text.replace("，。", "，")  # 在逗号处断开的半句，不能念成说完了
            yield from st.voice.stream(Line(words, preset), stop)
    return speak


def converse(st: Any, emit: Emit, persona: str) -> Conversation:
    """识别 → 大模型 → 合成接力的对话。以后换成听说一体的模型，只改这里。"""
    from cyber_worker.infra.models import TURN_END
    from cyber_worker.infra.speech.turn_end import TurnEnd
    from cyber_worker.infra.speech.vad import SpeechMeter
    from cyber_worker.infra.speech.voice_service import RATE as OUT
    live = st.live

    def respond(said: str, stop: threading.Event, cut_in: bool) -> Iterator[spoken.Part]:
        if live.voice_asked():  # 帮手在等你回答：原话交过去，不在这边猜
            return iter([spoken.Part(intent=said)])
        return spoken.reply(st.app.llm, speaker(st, stop), said, stop, live.voice_history(), persona,
                            "；".join(live.work_lines()), cut_in)

    def read(text: str, stop: threading.Event) -> Iterator[spoken.Part]:
        cut = spoken.Clauses()
        speak = speaker(st, stop)
        for clause in brief([*cut.feed(text), *cut.close()]):
            shown = clause
            for sound in speak(clause):
                yield spoken.Part(shown, sound)
                shown = ""
            if shown:
                yield spoken.Part(shown)

    return TalkSession(
        speech_prob=SpeechMeter(live.speech_models / "silero_vad.onnx"),
        transcribe=lambda samples: "".join(s.text for s in live.speech.transcribe(samples, RATE)),
        respond=respond, read=read, act=lambda said, ack, intent: live.voice_do(said, ack, intent, persona),
        record=live.voice_said, emit=emit, out_rate=OUT, finished=TurnEnd(live.speech_models / TURN_END))


READ_MAX = 90  # 字：干活的结果念到这里，剩下的在屏幕上看


def brief(clauses: Iterable[str]) -> list[str]:
    """长结果只念开头几句。"""
    out: list[str] = []
    for clause in clauses:
        if out and sum(map(len, out)) + len(clause) > READ_MAX:
            return [*out, "剩下的在屏幕上。"]
        out.append(clause)
    return out


def _prepare(st: Any) -> None:
    """识别和合成先读进内存：第一句不用多等。"""
    with suppress(Exception):  # 没备成：真用到时再报
        st.live.speech.transcribe(np.zeros(RATE // 2, np.float32), RATE)
    with suppress(Exception):
        st.voice.warm()


@router.websocket("/talk")
async def talk(socket: WebSocket) -> None:
    st = socket.app.state.studio
    await socket.accept()
    loop = asyncio.get_running_loop()
    out: asyncio.Queue[dict | tuple[int, bytes] | None] = asyncio.Queue()

    def emit(event: dict | tuple[int, bytes] | None) -> None:
        with suppress(RuntimeError):  # 工作室正在退出
            loop.call_soon_threadsafe(out.put_nowait, event)

    if lack := lacking(st):
        await socket.send_text(json.dumps({"type": "over", "why": lack}, ensure_ascii=False))
        await socket.close()
        return
    mine = object()
    if (other := st.talking) is not None:
        other[1]({"type": "over", "why": "在另一处接着说了"})
        other[1](None)
    st.talking = (mine, emit)

    async def send() -> None:
        while (event := await out.get()) is not None:
            if isinstance(event, tuple):
                await socket.send_bytes(event[0].to_bytes(4, "little") + event[1])
            else:
                await socket.send_text(json.dumps(event, ensure_ascii=False))

    async def news(conversation: Conversation) -> None:
        seen: set[str] = set()
        await asyncio.to_thread(st.live.voice_news, seen)  # 以前的不念
        while True:
            await asyncio.sleep(NEWS_EVERY)
            for text in await asyncio.to_thread(st.live.voice_news, seen):
                conversation.notice(text)

    async def hear(conversation: Conversation) -> None:
        while (got := await socket.receive())["type"] != "websocket.disconnect":
            if pcm := got.get("bytes"):
                if len(pcm) <= FRAME_MAX:
                    conversation.feed(pcm)
            elif said := got.get("text"):
                with suppress(ValueError, KeyError, TypeError, AttributeError):
                    at = json.loads(said)
                    conversation.played(int(at["turn"]), float(at["played"]))

    conversation: Conversation | None = None
    jobs: list[asyncio.Task] = []
    try:
        first = json.loads(await socket.receive_text())
        persona = str(first.get("persona") or "")[:2000] if isinstance(first, dict) else ""
        threading.Thread(target=_prepare, args=(st,), daemon=True, name="talk-warm").start()
        conversation = await asyncio.to_thread(converse, st, emit, persona)
        emit({"type": "ready", "quiet": st.app.quiet.active()})
        jobs = [asyncio.create_task(x) for x in (send(), hear(conversation), news(conversation))]
        await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass  # 页面关了、刷新了
    finally:
        if st.talking is not None and st.talking[0] is mine:
            st.talking = None
        if conversation is not None:
            conversation.close()
        for job in jobs:
            job.cancel()
        with suppress(RuntimeError, WebSocketDisconnect):
            await socket.close()
