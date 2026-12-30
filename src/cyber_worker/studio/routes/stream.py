"""直播推流：ingest 设置（config.toml [stream]；stream key 只存 .env 的 STREAM_KEY，不回传页面）、开播 / 停播，
状态以 `stream` 事件推给页面。"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.automation.broadcast import stream as streaming
from cyber_worker.config import save_env, save_value
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/stream")

KEY = "STREAM_KEY"
ON_AIR = ("connecting", "live", "reconnecting", "switching")  # 开着播的状态


def _env_file(app) -> Path:
    return (app.config_path.parent if app.config_path else Path(".")) / ".env"


def stream_key(app) -> str | None:
    """STREAM_KEY：先读环境变量，再读 .env。"""
    if os.environ.get(KEY):
        return os.environ[KEY]
    try:
        lines = _env_file(app).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        name, sep, value = line.partition("=")
        if sep and name.strip() == KEY:
            return value.strip().strip("'\"") or None
    return None


def output(st) -> streaming.LiveStream:
    """每个 studio 一路 RTMP 输出；帧源是当前聚焦 worker 的直播帧。"""
    out = getattr(st, "stream", None)
    if out is None:
        live = st.live
        last = {"state": "off"}

        def on_status(s: dict) -> None:
            st.hub.publish({"type": "stream", **s})
            bus = getattr(live, "audio", None)
            if bus is not None:  # 开着播时从声音总线收游戏声音、操作音效；停了就退订，没人听时不抓声音
                (bus.subscribe if s.get("state") in ON_AIR else bus.unsubscribe)(st.stream.audio)
            if s.get("state") == "live" and last["state"] not in ("live", "switching"):  # 开播 / 重连成功：通知推送渠道
                from cyber_worker.engine.ports.notify import LIVE, Notice
                again = last["state"] == "reconnecting"
                st.notifier.publish(Notice(LIVE, "直播重连上了" if again else "开播了",
                                           f"平台：{streaming.platform(st.app.config.stream.platform).name}"))
            if s.get("state") in ("off", "failed"):
                _mute(st)  # 推流停了：不再收声音
            if s.get("state") in ("off", "failed") and getattr(st, "stream_scene", False):
                st.stream_scene = False  # 推流断了没再连（失败、子进程退出）：场景源不再给它留着
                st.scene.release()
            last["state"] = s.get("state", "off")

        scene = st.scene

        def frame():  # 场景源起来了推场景（和全屏看直播一样），还没起来推当前帮手的直播画面
            return scene.frame() if scene.ready else live.frame()

        def version():
            return ("scene", scene.frame_at()) if scene.ready else live.frame_version

        out = st.stream = streaming.LiveStream(frame, version, on_status=on_status)
    return out


def _hear(st, out: streaming.LiveStream) -> None:
    """开播：推流收声音总线上的声音（游戏声音），再按正在直播的帮手的步骤合成操作音效（和录像一样，不靠页面开着）。"""
    from cyber_worker.automation.broadcast.cursor import FocusSounds
    live = st.live
    if getattr(st, "stream_sounds", None) is not None:
        return
    live.audio.subscribe(out.audio)
    st.stream_sounds = FocusSounds(live.worker_steps, live.sound_on, out.audio)
    st.stream_sounds.start()


def _mute(st) -> None:
    sounds = getattr(st, "stream_sounds", None)
    if sounds is None:
        return
    st.stream_sounds = None
    sounds.stop()
    out = getattr(st, "stream", None)
    if out is not None:
        st.live.audio.unsubscribe(out.audio)


def server_of(cfg) -> str:
    """推流地址：你填的优先，没填用平台的默认地址。"""
    return cfg.url or streaming.platform(cfg.platform).url


def payload(st) -> dict:
    cfg = st.app.config.stream
    key = stream_key(st.app)
    out = getattr(st, "stream", None)
    return {
        "platforms": [streaming.to_dict(p) for p in streaming.PLATFORMS],
        "qualities": [{"id": q.id, "label": q.label, "note": q.note} for q in streaming.QUALITIES],
        "platform": streaming.platform(cfg.platform).id,
        "url": server_of(cfg),
        "quality": streaming.quality(cfg.quality).id,
        "has_key": bool(key),
        "key_tail": key[-4:] if key and len(key) > 8 else "",
        "status": out.status if out is not None else {"state": "off"},
    }


class StreamPatch(BaseModel):
    platform: str | None = None
    url: str | None = None
    quality: str | None = None
    key: str | None = None


def _apply(st, body: StreamPatch) -> None:
    app, cfg = st.app, st.app.config.stream
    if body.platform is not None:
        if body.platform not in {p.id for p in streaming.PLATFORMS}:
            raise HTTPException(400, "没有这个直播平台")
        if body.platform != cfg.platform and body.url is None:
            cfg.url = ""  # 换了平台：上一个平台的地址不能留着，回到新平台的默认地址
            body.url = ""
        cfg.platform = body.platform
    if body.url is not None:
        url = body.url.strip()
        if url and not streaming.valid_server(url):
            raise HTTPException(400, "推流地址要以 rtmp:// 或 rtmps:// 开头")
        cfg.url = url
    if body.quality is not None:
        if body.quality not in {q.id for q in streaming.QUALITIES}:
            raise HTTPException(400, "没有这个清晰度")
        cfg.quality = body.quality
    if app.config_path is not None:
        for name in ("platform", "url", "quality"):
            if getattr(body, name) is not None:
                save_value(app.config_path, "stream", name, getattr(cfg, name))
    if body.key is not None and body.key.strip():
        save_env(_env_file(app), KEY, body.key.strip())


@router.get("")
def get_stream(request: Request):
    return payload(studio(request))


def _target(st) -> str | None:
    """现在的设置拼出来的推流 URL；缺推流码或地址返回 None。"""
    cfg, key = st.app.config.stream, stream_key(st.app)
    server = server_of(cfg)
    return streaming.push_url(server, key) if key and streaming.valid_server(server) else None


@router.patch("")
def update(body: StreamPatch, request: Request):
    st = studio(request)
    _apply(st, body)
    out = getattr(st, "stream", None)
    if out is not None and out.on and (url := _target(st)):  # 直播中改了设置：马上按新设置重新连（断一两秒）
        threading.Thread(target=out.switch, args=(url, streaming.quality(st.app.config.stream.quality)),
                         daemon=True, name="stream-switch").start()
    data = payload(st)
    st.hub.publish({"type": "stream_settings", **{k: v for k, v in data.items() if k != "status"}})
    return data


def go_live(st) -> None:
    """开播（按钮和助手的命令共用）。没填推流码、地址抛 ValueError（说人话）。"""
    cfg = st.app.config.stream
    key = stream_key(st.app)
    if not key:
        raise ValueError("先填推流码：在直播平台的开播设置里复制")
    server = server_of(cfg)
    if not streaming.valid_server(server):
        raise ValueError("先填推流地址（rtmp:// 开头），在 设置 › 录像与直播 里")
    out = output(st)
    was_on = out.on
    out.start(streaming.push_url(server, key), streaming.quality(cfg.quality))
    if out.on:
        _hear(st, out)
    if not was_on and out.on and not getattr(st, "stream_scene", False):
        st.stream_scene = True  # 场景源在后台开（要几秒），开好之前先推帮手的画面
        threading.Thread(target=st.scene.acquire, daemon=True, name="stream-scene").start()


def stop_live(st) -> None:
    out = getattr(st, "stream", None)
    _mute(st)
    if out is not None:
        out.stop()
    if getattr(st, "stream_scene", False):
        st.stream_scene = False
        st.scene.release()


def is_live(st) -> bool:
    out = getattr(st, "stream", None)
    return bool(out is not None and out.on)


@router.post("/start")
def start(request: Request, body: StreamPatch | None = None):
    """开播；随请求带来的设置（首次开播弹窗）先保存。"""
    st = studio(request)
    if body is not None:
        _apply(st, body)
    try:
        go_live(st)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return payload(st)


@router.post("/stop")
def stop(request: Request):
    st = studio(request)
    stop_live(st)
    return payload(st)
