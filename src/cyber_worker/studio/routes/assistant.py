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


class CoverRequest(BaseModel):
    storage: dict[str, str] = {}  # 页面的 localStorage（cw.*）：全屏窗口的网页视图和浏览器不共用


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
def state(request: Request, worker: str = ""):
    """worker：只看这个帮手（它自己的直播场景用）；空 = 你正看着的那个。"""
    live = studio(request).live
    return {"supported": live.supported, "run": live.worker_state(worker) if worker else live.state()}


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
        steered = kind is True or kind == "stopped"  # 停掉一个帮手也是对它说的话：页面照插话那样冒气泡
        said = kind in ("answered", "asked")  # 总管自己回了一句：页面照聊天那样显示
        queued = kind == "queued"  # 排队：as = 轮到时那件事的文字（页面靠它认出是哪一句轮到了），place = 视频的队里排第几个
        return {"id": run_id, "steered": steered, "queued": queued, "dispatched": kind == "dispatched",
                "as": live.queued_as if queued else "", "place": live.queued_place if queued else 0,
                "answer": live.spoken if said else "", "options": live.spoken_options if said else [],
                "sticker": live.spoken_sticker if said else None,
                "n": (live.state() or {}).get("told", 0) if steered else 0,
                "shown": live.answered_as if kind is True else ""}  # 回答问题时聊天里写什么（回序号 → 选的那一项）
    except LiveBusy as e:
        raise HTTPException(409, "上一个任务还在做，先等它做完或点「停下」") from e
    except LiveError as e:
        raise HTTPException(400, f"{e}。{e.hint}" if e.hint else str(e)) from e


@router.post("/cover")
def cover(body: CoverRequest, request: Request):
    """macOS 上的全屏：开一个盖满屏幕的窗口。ok 为 False 时页面用浏览器自己的全屏。"""
    from cyber_worker.studio.cover import open_cover

    storage = {k: v for k, v in body.storage.items() if k.startswith("cw.")}
    url = f"{str(request.base_url).rstrip('/')}/apps?cover=1"
    return {"ok": open_cover(studio(request).user_data, url, storage)}


class ViewReport(BaseModel):
    full: bool | None = None
    chat: bool | None = None
    draft: str | None = None
    storage: dict[str, str] | None = None  # 页面的 localStorage（cw.*）：场景窗口打开时带上


@router.post("/view")
def report_view(body: ViewReport, request: Request):
    """你看到的样子（全屏没有、聊天开没开、输入框里的字）：直播场景页照着显示。"""
    st = studio(request)
    st.base_url = str(request.base_url).rstrip("/")
    view = st.scene_view
    if body.storage is not None:
        view["storage"] = {k: v for k, v in body.storage.items() if k.startswith("cw.")}
    for key in ("full", "chat", "draft"):
        if getattr(body, key) is not None:
            view[key] = getattr(body, key)
    st.hub.publish({"type": "scene_view", **{k: view.get(k) for k in ("full", "chat", "draft")}})
    return {"ok": True}


@router.get("/view")
def get_view(request: Request):
    view = studio(request).scene_view
    return {k: view.get(k) for k in ("full", "chat", "draft")}


class StopRequest(BaseModel):
    worker: str = ""  # 停哪个帮手；空 = 都停


class FocusRequest(BaseModel):
    worker: str


@router.post("/stop")
def stop(request: Request, body: StopRequest | None = None):
    return {"stopped": studio(request).live.cancel(body.worker if body else "")}


@router.post("/focus")
def focus(body: FocusRequest, request: Request):
    """帮手栏上点了一个：直播窗和思考链换成它的。"""
    if not studio(request).live.focus(body.worker):
        raise HTTPException(404, "这个帮手已经做完了")
    return {"ok": True}


@router.websocket("/live")
async def live_stream(socket: WebSocket):
    """文字帧是进度（JSON），二进制帧是画面（JPEG）。"""
    live = socket.app.state.studio.live
    worker = socket.query_params.get("worker", "")  # 只看这个帮手（它自己的直播场景）；空 = 你正看着的那个
    await socket.accept()
    gone = asyncio.create_task(socket.receive())  # 页面关了、工作室要退出时收到这个，不然循环一直不结束，Ctrl+C 也退不掉
    seen, seen_frame = -1, -1
    try:
        while not gone.done():
            if live.version != seen:
                seen = live.version
                await socket.send_text(json.dumps(live.worker_state(worker) if worker else live.state(), ensure_ascii=False))
            version, shot = live.worker_frame(worker) if worker else (live.frame_version, None)
            if version != seen_frame:
                seen_frame = version
                shot = shot if worker else live.frame()
                if shot:
                    await socket.send_bytes(shot)
            await asyncio.sleep(PUSH_GAP)
    except (WebSocketDisconnect, RuntimeError):
        pass  # 页面关了或刷新了
    finally:
        gone.cancel()
