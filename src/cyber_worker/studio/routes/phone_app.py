"""手机 App 用的几个接口：通知的长连接、通知里的图、在通知上直接回话、按住说话的识别。"""
from __future__ import annotations

import asyncio
import json
import threading
import time

import numpy as np
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from cyber_worker.engine.ports.notify import Inbound
from cyber_worker.engine.ports.speech import SpeechUnavailable
from cyber_worker.infra.notify.phone import BOT_ID
from cyber_worker.studio.routes.edit import studio
from cyber_worker.studio.routes.settings import payload

router = APIRouter(prefix="/api/phone")

LOOK_EVERY = 0.5    # 隔多久看一次有没有新的（秒）
BEAT = 45.0         # 没有新的也报个平安：手机靠它知道连接没断
RATE = 16000        # 手机传来的声音：16 kHz、单声道、16 位
SPEECH_MAX = RATE * 2 * 120  # 一次最多两分钟
TOO_SHORT = RATE * 2 // 4    # 不到四分之一秒：误碰


@router.get("/look")
def look(request: Request) -> dict:
    """外观、语音播报和电脑是同一份设置：手机打开时来对一次，之后靠 settings 事件。"""
    now = payload(studio(request))
    return {k: now[k] for k in ("theme", "voice_ready", "voice_broadcast", "voice_device", "quiet_now", "quiet_to")}


@router.get("/notices")
async def notices(request: Request, after: int = 0):
    """一行一条 JSON，连着不断：先报助手是谁、从哪条开始，再有一条发一条。after：手机上次取到哪条，0 = 从现在起。"""
    st = studio(request)
    channel = st.phone_channel
    p = (await asyncio.to_thread(st.app.persona_store.load) or [{}])[0] if st.app.persona_store is not None else {}
    at = after or channel.now()

    async def lines():
        nonlocal at
        yield _line({"hello": {"name": p.get("name") or "助手", "face": p.get("portrait") or "🤖"}, "id": at})
        beat = time.monotonic()
        while not channel.closed and not await request.is_disconnected():
            for item in channel.since(at):
                at = item["id"]
                yield _line(item)
                beat = time.monotonic()
            if time.monotonic() - beat > BEAT:
                beat = time.monotonic()
                yield b"\n"
            await asyncio.sleep(LOOK_EVERY)
    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


def _line(item: dict) -> bytes:
    return json.dumps(item, ensure_ascii=False).encode() + b"\n"


@router.get("/image/{item_id}")
def image(item_id: int, request: Request):
    path = studio(request).phone_channel.image(item_id)
    if path is None:
        raise HTTPException(404, "这张图不在了")
    return FileResponse(path)


class Reply(BaseModel):
    text: str
    run: str = ""  # 回的是哪件事的提问


@router.post("/reply")
def reply(body: Reply, request: Request):
    """在通知上点了按钮或直接回了一句：和聊天软件里回话走同一条路。"""
    st = studio(request)
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "什么都没写")
    if body.run and (st.live.run_status(body.run) or {}).get("status") != "waiting":
        raise HTTPException(409, "这个问题已经答过了")  # 不拦的话「1」会被当成新派的活
    # 可能要先问模型这句话是什么意思：不让手机等着，有回话会再发一条通知
    threading.Thread(target=st.notifier.heard, args=(BOT_ID, Inbound(text)), daemon=True, name="phone-reply").start()
    return {"ok": True}


@router.post("/speech")
async def speech(request: Request):
    """按住说话：正文是 16 kHz 单声道 16 位的声音，回认出来的字。声音不留。"""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > SPEECH_MAX:
            raise HTTPException(413, "说得太长了，分几次说")
    if len(body) < TOO_SHORT:
        return {"text": ""}
    samples = np.frombuffer(bytes(body[:len(body) // 2 * 2]), "<i2").astype(np.float32) / 32768
    try:
        got = await asyncio.to_thread(studio(request).live.speech.transcribe, samples, RATE)
    except SpeechUnavailable as e:
        raise HTTPException(409, "电脑上还没下载语音识别：到电脑的 设置 › 功能组件 里下载") from e
    return {"text": "".join(s.text for s in got).strip()}
