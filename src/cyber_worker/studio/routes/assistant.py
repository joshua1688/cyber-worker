"""助手窗 / 直播窗：发起任务、停下、推真实画面和进度。任务本身在 automation/live.py。"""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from contextlib import suppress
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from cyber_worker.automation.agent.chat_log import PAGE
from cyber_worker.automation.broadcast.listen import LiveAudio
from cyber_worker.automation.live import LiveBusy, LiveError
from cyber_worker.infra.notify import phone
from cyber_worker.studio import chat_shot, spoken_persona
from cyber_worker.studio.phone_access import PHONE_HEADER
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/assistant")

PUSH_GAP = 1 / 25  # 多久看一次有没有新东西
AUDIO_GAP = 0.04   # 秒：直播的声音多久送一小段


class SoundEvent(BaseModel):
    kind: Literal["click", "double", "press", "release", "key", "type", "scroll", "hover", "shutter"]
    dy: int = 0
    dx: int = 0
    button: Literal["left", "right", "middle"] = "left"
    label: str = ""
    text: str = ""
    count: int = 1  # 一个手势里点了几下（助手的双击是一个手势，响两下）
    run: str = ""  # 哪件事的第几下操作：同一下只放一次（全屏窗口和原页面、开着几个页面都在发）
    n: int = 0


PLAYED_KEEP = 200  # 记住最近放过的几下
_played: dict[tuple[str, int], None] = {}


def first_time(run: str, n: int) -> bool:
    """这一下（某件事的第 n 下操作）还没放过：记下来返回 True；放过了 False。没带编号的一律放。"""
    if not run or n <= 0:
        return True
    key = (run, n)
    if key in _played:
        return False
    _played[key] = None
    while len(_played) > PLAYED_KEEP:
        _played.pop(next(iter(_played)))
    return True


class RunRequest(BaseModel):
    text: str
    persona: str = ""
    grit: int | None = None  # 人格的勤奋（1–10）；老页面不带
    workflow: str = ""  # 点名要跑的工作流（起始窗口、新手引导的例子）：不经过模型
    inputs: dict[str, str] = {}  # 它的变量填什么


class CoverRequest(BaseModel):
    storage: dict[str, str] = {}  # 页面的 localStorage（cw.*）：全屏窗口的网页视图和浏览器不共用


class ReachRequest(BaseModel):
    why: Literal["morning", "night", "care"]
    persona: str = ""
    away: bool = False  # 页面没在看：只在你最近是在聊天软件里说话时才说（发到那里）


@router.post("/reach")
def reach(body: ReachRequest, request: Request):
    """它主动找你说一句：时机页面看（在线时间、你一阵没说话、个性的主动），这里只问模型说什么。不说就是 null。"""
    live = studio(request).live
    text = live.reach(body.why, body.persona, body.away)
    return {"text": text, "entry": live.reach_entry if text else ""}


@router.post("/sound")
def sound(ev: SoundEvent, request: Request):
    """放现有的操作音效，跟「操作音效」设置走；只放声音，不画真实屏幕上的特效。"""
    effects = studio(request).app.effects
    if effects is None or not effects.sound_enabled or not first_time(ev.run, ev.n):
        return {"played": False}
    effects.sound.play(ev.kind, label=ev.label, text=ev.text, button=ev.button, dy=ev.dy, dx=ev.dx,
                       count=ev.count)
    return {"played": True}


@router.get("/cursor")
def cursor():
    """Agent 的光标就用系统现在的箭头。取不到（非 macOS）就 404，页面自己画一个。"""
    if sys.platform != "darwin":
        raise HTTPException(404)
    from cyber_worker.automation.io.mac_live import system_cursor

    got = system_cursor()
    if got is None:
        raise HTTPException(404)
    png, hx, hy = got
    return Response(png, media_type="image/png", headers={"X-Hotspot": f"{hx},{hy}"})


@router.get("/watermark")
def watermark(w: int = 1920, h: int = 1080):
    """录像右上角的水印，给直播窗照样画：同一张图、同一个位置、同样的透明度（画面 w × h 里的点）。"""
    import base64

    from cyber_worker.automation.broadcast import watermark as mark

    w, h = max(160, min(7680, w)), max(90, min(4320, h))
    x, y = mark.placement(w, h)
    return {"src": "data:image/png;base64," + base64.b64encode(mark.png(h)).decode(), "x": x, "y": y,
            "opacity": mark.OPACITY}


@router.get("/state")
def state(request: Request, worker: str = ""):
    """worker：只看这个帮手（它自己的直播场景用）；空 = 你正看着的那个。"""
    live = studio(request).live
    return {"supported": live.supported, "run": live.worker_state(worker) if worker else live.state()}


BOOT = uuid.uuid4().hex  # 这次启动的编号：页面看它变了，就知道重启前在做的那些不会再有消息


@router.get("/transcript")
def transcript(request: Request, before: str = "", limit: int = PAGE, quote: str = ""):
    """聊天记录，一次一页：不给 before 是最新的一页，给了是那一条之前的（页面往上翻时用）。more：还有更早的。
    quote：点了引用，从那句原话一直取到 before；原话不在了 items 是空的。"""
    live, drafts = studio(request).live, getattr(studio(request), "draft_cards", None)
    fill = drafts.fill if drafts is not None else list
    if quote:
        items, more = live.transcript_until_quote(before, quote) or ([], False)
        return {"items": fill(items), "more": more, "next": None}
    items, more = live.transcript_page(before, limit)
    return {"items": fill(items), "more": more, "next": None if before else live.next_offer(),
            "queued": [] if before else live.waiting_words(), "boot": BOOT}


@router.get("/transcript/days")
def transcript_days(request: Request):
    """聊过的日子 → 那天最早一条的编号（导出聊天截图时按日期选）。"""
    return {"days": studio(request).live.transcript_days(skip=chat_shot.KIND)}


@router.post("/run")
def run(body: RunRequest, request: Request):
    try:
        live = studio(request).live
        live.grit = body.grit if body.grit is not None else live.grit
        run_id, kind = live.say(body.text, body.persona, body.workflow, body.inputs)
        store = studio(request).app.persona_store
        if body.persona and store is not None:
            spoken_persona.save(studio(request).user_data, body.persona, live.grit, (store.load() or [{}])[0])
        if request.headers.get(PHONE_HEADER):  # 手机 App 里说的：切到后台以后，提问和结果发到手机通知
            live.said_away()
            notifier = getattr(studio(request), "notifier", None)
            if notifier is not None:
                notifier.claim(phone.BOT_ID, str(run_id or ""), kind, body.text)
        steered = kind is True or kind == "stopped"  # 停掉一个帮手也是对它说的话：页面照插话那样冒气泡
        said = kind in ("answered", "asked")  # 总管自己回了一句：页面照聊天那样显示
        queued = kind == "queued"  # 排队：as = 轮到时那件事的文字（页面靠它认出是哪一句轮到了），place = 视频的队里排第几个
        return {"id": run_id, "steered": steered, "queued": queued, "dispatched": kind == "dispatched",
                "as": live.queued_as if queued else "", "place": live.queued_place if queued else 0,
                "entry": live.spoken_entry if said else "",
                "answer": live.spoken if said else "", "options": live.spoken_options if said else [],
                "sticker": live.spoken_sticker if said else None,
                "n": (live.state() or {}).get("told", 0) if steered else 0,
                "shown": live.answered_as if kind is True else ""}  # 回答问题时聊天里写什么（回序号 → 选的那一项）
    except LiveBusy as e:
        raise HTTPException(409, "上一个任务还在做，先等它做完或点「停下」") from e
    except LiveError as e:
        raise HTTPException(400, f"{e}。{e.hint}" if e.hint else str(e)) from e


@router.get("/cover")
def cover_state(request: Request):
    """全屏窗口还在不在：页面以为自己被盖着时隔一会儿问一次（全屏窗口被关掉、工作室重启都不一定通知得到页面）。"""
    from cyber_worker.studio.cover import cover_open
    return {"open": cover_open(studio(request).user_data)}


@router.post("/cover")
def cover(body: CoverRequest, request: Request):
    """macOS 上的全屏：开一个盖满屏幕的窗口。ok 为 False 时页面用浏览器自己的全屏。"""
    from cyber_worker.studio.cover import open_cover

    storage = {k: v for k, v in body.storage.items() if k.startswith("cw.")}
    url = f"{str(request.base_url).rstrip('/')}/apps?cover=1"
    return {"ok": open_cover(studio(request).user_data, url, storage)}


VIEW_KEYS = ("full", "chat", "draft", "worker", "said")


class ViewReport(BaseModel):
    full: bool | None = None
    chat: bool | None = None
    draft: str | None = None
    worker: str | None = None  # 你正看着哪个帮手：只有它的录像场景跟着你的样子
    said: dict | None = None  # 它干活时你刚发出的一句 {n, text}：录像场景当场冒你的气泡
    storage: dict[str, str] | None = None  # 页面的 localStorage（cw.*）：场景窗口打开时带上


@router.post("/view")
def report_view(body: ViewReport, request: Request):
    """你看到的样子（全屏没有、聊天开没开、输入框里的字、正看着哪个帮手）：直播和录像的场景页照着显示。"""
    st = studio(request)
    st.base_url = str(request.base_url).rstrip("/")
    view = st.scene_view
    if body.storage is not None:
        view["storage"] = {k: v for k, v in body.storage.items() if k.startswith("cw.")}
    before, said = view.get("draft") or "", (view.get("said") or {}).get("n")
    for key in VIEW_KEYS:
        if getattr(body, key) is not None:
            view[key] = getattr(body, key)
    worker = view.get("worker") or ""
    if worker and body.said and body.said.get("n") != said:  # 你发出去了：没报过来的最后几个字先补上声音，再一声回车
        text = str(body.said.get("text") or "")
        if text != before and text.startswith(before):
            st.live.you_typed(worker, before, text)
        st.live.you_typed(worker, "", "", sent=True)
    elif worker and body.draft is not None and body.draft != before:  # 打了字、删了字：一下一声
        sent = str((view.get("said") or {}).get("text") or "")
        if not (body.draft == "" and before and before == sent):  # 发出去以后输入框清空：不是你一个个删的，不响退格
            st.live.you_typed(worker, before, body.draft)
    st.hub.publish({"type": "scene_view", **{k: view.get(k) for k in VIEW_KEYS}})
    return {"ok": True}


@router.get("/view")
def get_view(request: Request):
    view = studio(request).scene_view
    return {k: view.get(k) for k in VIEW_KEYS}


class StopRequest(BaseModel):
    worker: str = ""  # 停哪个帮手；空 = 都停


class FocusRequest(BaseModel):
    worker: str


@router.post("/stop")
def stop(request: Request, body: StopRequest | None = None):
    return {"stopped": studio(request).live.cancel(body.worker if body else "")}


@router.post("/takeover")
def take_over(request: Request, body: StopRequest | None = None):
    """你来操作：帮手正在用的窗口挪到你的屏幕上，它停下来等你交还（worker 空 = 正看着的那个）。"""
    try:
        name = studio(request).live.take_over(body.worker if body else "")
    except LiveError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True, "program": name}


@router.post("/handback")
def hand_back(request: Request, worker: str = "", body: StopRequest | None = None):
    """你操作完了，交还给助手（直播窗的按钮、助手浏览器工具栏上的按钮都调这里；worker 空 = 接管着的那个）。"""
    return {"ok": studio(request).live.hand_back(worker or (body.worker if body else ""))}


class SecretsRequest(BaseModel):
    worker: str = ""
    values: dict[str, str]  # 账号 / 密码 / 验证码 → 内容

    def __repr__(self) -> str:  # 出错日志里也不带真值
        return f"SecretsRequest(worker={self.worker!r}, values=<{len(self.values)} 项>)"

    __str__ = __repr__


@router.post("/secrets")
def give_secrets(body: SecretsRequest, request: Request):
    """选项里填了账号、密码：真值只放进那个帮手这件事的内存，不走对话、不写日志；回代号。"""
    try:
        names = studio(request).live.give_secrets(body.worker, body.values)
    except LiveError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True, "names": names}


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


@router.websocket("/audio")
async def live_audio(socket: WebSocket):
    """直播的声音（手机上看直播）：二进制帧 = 48 kHz int16 立体声 PCM，安静时不发；
    文字帧 {"speaking": 是不是正在念}，变了才发，说的是紧跟着的那段声音。"""
    st = socket.app.state.studio
    live = st.live
    await socket.accept()
    gone = asyncio.create_task(socket.receive())
    audio = LiveAudio(live.audio, live.worker_steps, live.sound_on, st.narration.phones)
    audio.start()
    speaking = False
    live.hear_programs()  # 没在录像时没人收程序的声音：现在开始收
    try:
        while not gone.done():
            pcm = audio.take()
            if audio.speaking != speaking:
                speaking = not speaking
                await socket.send_json({"speaking": speaking})
            if pcm:
                await socket.send_bytes(pcm)
            await asyncio.sleep(AUDIO_GAP)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        audio.stop()
        gone.cancel()
        with suppress(asyncio.CancelledError, RuntimeError):
            await gone
