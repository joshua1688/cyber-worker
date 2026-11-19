"""设置 › 推送：通知渠道（机器人）的列表、添加、管理（订阅的事件、是否接收消息）、测试、删除。

非密钥配置写 config.toml 的 [notify.<id>]（platform / name / events / inbound / target 及非密钥字段）；
密钥字段只写 .env 的 NOTIFY_<ID>_<FIELD>，不回传页面、不进日志。"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.config import delete_section, save_env, save_value
from cyber_worker.engine.notify import Bot, Notifier
from cyber_worker.engine.ports.notify import ASK, DONE, FAILED, KINDS, LIVE, RECORDING, REVIEW, Notice, NotifyError
from cyber_worker.infra.notify import platforms
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/notify")

DEFAULT_EVENTS = (ASK, REVIEW, DONE, FAILED)
# 事件类型 → 标题、说明（双向渠道的说明 / 仅推送的说明；{name} = 平台名）
KIND_TEXT = {
    ASK: ("助手问你问题", "直接在{name}里回答，它接着干", "附问题内容"),
    REVIEW: ("审核里有待处理的", "在{name}里回「发 N」或「不发 N」", "附要发的内容"),
    DONE: ("任务做完了", "附结果和用时", "附结果和用时"),
    FAILED: ("任务失败了", "附原因", "附原因"),
    LIVE: ("开播了", "开播、断线重连时说一声", "开播、断线重连时说一声"),
    RECORDING: ("每局录像", "附局数和得分", "附局数和得分"),
}
TEST_TEXT = "测试消息：赛博打工人连上了。以后有事会在这里告诉你。"


def _env_file(app) -> Path:
    return (app.config_path.parent if app.config_path else Path(".")) / ".env"


def _env_name(bot_id: str, key: str) -> str:
    return f"NOTIFY_{bot_id}_{key}".upper()


def _read_env(app, name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    try:
        lines = _env_file(app).read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        k, sep, v = line.partition("=")
        if sep and k.strip() == name:
            return v.strip().strip("'\"")
    return ""


def _sections(app) -> dict[str, dict]:
    extra = app.config.model_extra or {}
    raw = extra.get("notify") or {}
    return {k: dict(v) for k, v in raw.items() if isinstance(v, dict)}


def _set_section(app, bot_id: str, key: str, value) -> None:
    extra = app.config.model_extra
    if extra is not None:
        extra.setdefault("notify", {}).setdefault(bot_id, {})[key] = value
    if app.config_path is not None:
        save_value(app.config_path, f"notify.{bot_id}", key, value)


def _events(sec: dict) -> set[str]:
    raw = sec.get("events")
    if raw is None:
        return set(DEFAULT_EVENTS)
    return {e for e in str(raw).split(",") if e in KINDS}


def _channel(st, bot_id: str, sec: dict):
    p = platforms.platform(sec.get("platform", ""))
    values = {f.key: (_read_env(st.app, _env_name(bot_id, f.key)) if f.secret else str(sec.get(f.key, ""))) for f in p.fields}
    return platforms.build(p.id, values, str(sec.get("target", "")),
                           on_bind=lambda target, bid=bot_id: _set_section(st.app, bid, "target", target))


def notifier(st) -> Notifier:
    return st.notifier


def load_all(st) -> None:
    """工作室启动：读出配置里的机器人，接进分发器（连不上的照样列出来，状态显示错误）。"""
    for bot_id, sec in _sections(st.app).items():
        try:
            ch = _channel(st, bot_id, sec)
        except NotifyError as e:
            st.notify_errors[bot_id] = str(e)
            continue
        notifier(st).put(Bot(bot_id, str(sec.get("name", "")), ch, _events(sec), bool(sec.get("inbound", True))))


def _bot_dict(st, bot_id: str, sec: dict) -> dict:
    p = platforms.platform(sec.get("platform", "webhook"))
    bot = notifier(st).bots.get(bot_id)
    state, note = bot.channel.state if bot else ("error", st.notify_errors.get(bot_id, "没接上"))
    if bot and bot_id in st.notify_errors and state != "connected":
        state, note = "error", st.notify_errors[bot_id]
    return {"id": bot_id, "platform": p.id, "name": str(sec.get("name") or p.name), "two_way": p.two_way,
            "events": sorted(_events(sec)), "inbound": bool(sec.get("inbound", True)), "state": state, "note": note}


def payload(st) -> dict:
    return {
        "platforms": [platforms.to_dict(p) for p in platforms.PLATFORMS],
        "kinds": [{"id": k, "title": t, "two_way": a, "push_only": b} for k, (t, a, b) in KIND_TEXT.items()],
        "bots": [_bot_dict(st, bid, sec) for bid, sec in _sections(st.app).items()],
    }


@router.get("")
def get_all(request: Request):
    return payload(studio(request))


class AddBot(BaseModel):
    platform: str
    values: dict[str, str]
    name: str = ""


def _next_id(st) -> str:
    used = set(_sections(st.app))
    n = 1
    while f"n{n}" in used:
        n += 1
    return f"n{n}"


@router.post("")
def add(body: AddBot, request: Request):
    """连接：先验证凭据（能连上、能发），通过了才保存；仅推送和已知会话的渠道顺手发一条测试消息。"""
    st = studio(request)
    try:
        p = platforms.platform(body.platform)
        bot_id = _next_id(st)
        ch = platforms.build(p.id, body.values, on_bind=lambda target: _set_section(st.app, bot_id, "target", target))
        if hasattr(ch, "check"):
            ch.check()
        if not p.two_way or getattr(ch, "target", ""):
            ch.send(Notice("test", TEST_TEXT))
    except NotifyError as e:
        raise HTTPException(400, str(e)) from e
    for f in p.fields:
        value = str(body.values.get(f.key, "")).strip()
        if f.secret:
            save_env(_env_file(st.app), _env_name(bot_id, f.key), value)
        else:
            _set_section(st.app, bot_id, f.key, value)
    _set_section(st.app, bot_id, "platform", p.id)
    _set_section(st.app, bot_id, "name", body.name.strip() or p.name)
    _set_section(st.app, bot_id, "events", ",".join(DEFAULT_EVENTS))
    _set_section(st.app, bot_id, "inbound", p.two_way)
    target = getattr(ch, "target", "")
    if target:
        _set_section(st.app, bot_id, "target", target)
    st.notify_errors.pop(bot_id, None)
    notifier(st).put(Bot(bot_id, body.name.strip() or p.name, ch, set(DEFAULT_EVENTS), p.two_way))
    return _bot_dict(st, bot_id, _sections(st.app)[bot_id])


class PatchBot(BaseModel):
    events: list[str] | None = None
    inbound: bool | None = None
    name: str | None = None


def _sec(st, bot_id: str) -> dict:
    sec = _sections(st.app).get(bot_id)
    if sec is None:
        raise HTTPException(404, "没有这个机器人")
    return sec


@router.patch("/{bot_id}")
def update(bot_id: str, body: PatchBot, request: Request):
    st = studio(request)
    _sec(st, bot_id)
    bot = notifier(st).bots.get(bot_id)
    if body.events is not None:
        events = [e for e in body.events if e in KINDS]
        _set_section(st.app, bot_id, "events", ",".join(events))
        if bot:
            bot.events = set(events)
    if body.inbound is not None:
        _set_section(st.app, bot_id, "inbound", body.inbound)
        if bot:
            bot.inbound = body.inbound
    if body.name is not None and body.name.strip():
        _set_section(st.app, bot_id, "name", body.name.strip())
        if bot:
            bot.name = body.name.strip()
    return _bot_dict(st, bot_id, _sections(st.app)[bot_id])


@router.post("/{bot_id}/test")
def test(bot_id: str, request: Request):
    st = studio(request)
    _sec(st, bot_id)
    bot = notifier(st).bots.get(bot_id)
    if bot is None:
        raise HTTPException(400, st.notify_errors.get(bot_id, "这个机器人没接上：删掉重新添加"))
    try:
        bot.channel.send(Notice("test", TEST_TEXT))
    except NotifyError as e:
        raise HTTPException(400, str(e)) from e
    return _bot_dict(st, bot_id, _sections(st.app)[bot_id])


@router.delete("/{bot_id}")
def delete(bot_id: str, request: Request):
    st = studio(request)
    sec = _sec(st, bot_id)
    notifier(st).remove(bot_id)
    try:
        fields = platforms.platform(sec.get("platform", "")).fields
    except NotifyError:
        fields = ()
    for f in fields:
        if f.secret:
            save_env(_env_file(st.app), _env_name(bot_id, f.key), "")
    if st.app.config_path is not None:
        delete_section(st.app.config_path, f"notify.{bot_id}")
    (st.app.config.model_extra or {}).get("notify", {}).pop(bot_id, None)
    st.notify_errors.pop(bot_id, None)
    return payload(st)
