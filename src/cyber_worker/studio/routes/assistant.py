"""助手窗 / 直播窗：发起任务、停下、推真实画面和进度。任务本身在 flow/live.py。"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from cyber_worker.flow.live import LiveBusy, LiveError
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/assistant")

PUSH_GAP = 1 / 25  # 多久看一次有没有新东西


class SoundEvent(BaseModel):
    kind: Literal["click", "key", "type", "scroll"]
    dy: int = 0
    label: str = ""
    text: str = ""


class RunRequest(BaseModel):
    text: str
    persona: str = ""
    grit: int | None = None  # 人格的勤奋（1–10）；老页面不带
    flow: str = ""  # 点名要跑的流程（起始窗口的例子）：不经过模型


class ReachRequest(BaseModel):
    why: Literal["morning", "night", "care"]
    persona: str = ""


@router.post("/reach")
def reach(body: ReachRequest, request: Request):
    """它主动找你说一句：时机页面看（在线时间、你一阵没说话、个性的主动），这里只问模型说什么。不说就是 null。"""
    return {"text": studio(request).live.reach(body.why, body.persona)}


@router.post("/sound")
def sound(ev: SoundEvent, request: Request):
    """放现有的操作音效，跟「操作音效」设置走；只放声音，不画真实屏幕上的特效。"""
    effects = studio(request).app.effects
    if effects is None or not effects.sound_enabled:
        return {"played": False}
    effects.sound.play(ev.kind, label=ev.label, text=ev.text, button="left", dy=ev.dy)
    return {"played": True}


@router.get("/cursor")
def cursor():
    """Agent 的光标就用系统现在的箭头。取不到（非 macOS）就 404，页面自己画一个。"""
    if sys.platform != "darwin":
        raise HTTPException(404)
    from cyber_worker.flow.io.mac_live import system_cursor

    got = system_cursor()
    if got is None:
        raise HTTPException(404)
    png, hx, hy = got
    return Response(png, media_type="image/png", headers={"X-Hotspot": f"{hx},{hy}"})


@router.get("/state")
def state(request: Request):
    live = studio(request).live
    return {"supported": live.supported, "run": live.state()}


@router.get("/transcript")
def transcript(request: Request):
    """这次启动以来的聊天记录：页面打开、刷新、换页时照着重画，和模型记得的一致。程序重启才清空。"""
    return {"items": studio(request).live.transcript()}


@router.post("/run")
def run(body: RunRequest, request: Request):
    try:
        live = studio(request).live
        live.grit = body.grit if body.grit is not None else live.grit
        run_id, kind = live.say(body.text, body.persona, body.flow)
        steered = kind is True
        return {"id": run_id, "steered": steered, "queued": kind == "queued",
                "n": (live.state() or {}).get("told", 0) if steered else 0}
    except LiveBusy as e:
        raise HTTPException(409, "上一个任务还在做，先等它做完或点「停下」") from e
    except LiveError as e:
        raise HTTPException(400, f"{e}。{e.hint}" if e.hint else str(e)) from e


@router.post("/stop")
def stop(request: Request):
    return {"stopped": studio(request).live.cancel()}


@router.websocket("/live")
async def live_stream(socket: WebSocket):
    """文字帧是进度（JSON），二进制帧是画面（JPEG）。"""
    live = socket.app.state.studio.live
    await socket.accept()
    gone = asyncio.create_task(socket.receive())  # 页面关了、工作室要退出时收到这个，不然循环一直不结束，Ctrl+C 也退不掉
    seen, seen_frame = -1, -1
    try:
        while not gone.done():
            if live.version != seen:
                seen = live.version
                await socket.send_text(json.dumps(live.state(), ensure_ascii=False))
            if live.frame_version != seen_frame:
                seen_frame = live.frame_version
                shot = live.frame()
                if shot:
                    await socket.send_bytes(shot)
            await asyncio.sleep(PUSH_GAP)
    except (WebSocketDisconnect, RuntimeError):
        pass  # 页面关了或刷新了
    finally:
        gone.cancel()
