"""语音播报：有哪些声音，把一句想法合成出来给页面放。"""
from __future__ import annotations

import json
from dataclasses import asdict
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from cyber_worker.automation.broadcast.narration import Narration
from cyber_worker.engine.ports.tts import Line, VoiceUnavailable
from cyber_worker.engine.read_aloud import by_words, script
from cyber_worker.engine.voice_cast import FEATURED, VOICES
from cyber_worker.studio.routes.edit import studio
from cyber_worker.studio.routes.settings import voice_now

router = APIRouter(prefix="/api/voice")
SPEED = {"slow": 0.85, "normal": 1.0, "fast": 1.2}  # 语速三档，和 broadcast.js 的 RATE 一样


def aloud(st, device: str = "computer") -> bool:
    """现在能不能从这边（computer / phone）的喇叭念出来：开着、播报设备里有它，不在免打扰，也没在语音对话（声音会叠）。"""
    cfg = st.app.config.studio
    return cfg.voice_broadcast and cfg.voice_device in (device, "all") and not st.app.quiet.active() and st.talking is None


def recorded(st) -> bool:
    """要不要念进录像：只看录像自己的开关，喇叭关着、免打扰时照录；没下载这个组件就没有。"""
    return st.app.config.recording.voice and st.voice is not None and st.voice.available()


def lines_of(st, text: str) -> list[Line]:
    """一句想法拆成怎么念；没什么可念是空的。"""
    pieces = by_words(text)
    return script(pieces, voice_now(st)) if pieces else []


def narration_of(st) -> Narration:
    """播报进录像、进手机：后台自己合成、自己放，不靠页面。"""
    def to_phone(run: str) -> bool:
        return aloud(st, "phone") and st.voice is not None and st.voice.available() and st.live.watched_run() == run

    def speak(text: str) -> bytes | None:
        lines = lines_of(st, text)
        return st.voice.say(lines) if lines else None

    return Narration(st.live.capture_of, speak, lambda: recorded(st),
                     lambda: SPEED.get(st.app.config.studio.voice_speed, 1.0), to_phone)


class Say(BaseModel):
    text: str = Field(max_length=2000)
    step: str = Field("", max_length=80)  # 哪件事的第几步：同一步只给一个页面


@router.get("")
def voices():
    return {"featured": FEATURED, "voices": [{"name": v.name, "sex": v.sex, "style": v.style} for v in VOICES]}


@router.post("/say")
def say(body: Say, request: Request):
    """回一段 WAV；不该出声（关着、免打扰、没什么可念、来了更新的一句）回 204。"""
    st = studio(request)
    if not aloud(st):
        return Response(status_code=204)
    if body.step and not st.voice_turns.take(body.step):
        return Response(status_code=204, headers={"X-Voice-Elsewhere": "1"})
    lines = lines_of(st, body.text)
    if not lines:
        return Response(status_code=204)
    try:
        wav = st.narration.line(body.step, lambda: st.voice.say(lines)) if body.step else st.voice.say(lines)
    except VoiceUnavailable as e:
        raise HTTPException(409, str(e)) from e
    how = quote(json.dumps([asdict(x) for x in lines], ensure_ascii=False))  # 怎么念的：查语气对不对时看
    return Response(wav, media_type="audio/wav", headers={"X-Voice-Lines": how}) if wav else Response(status_code=204)
