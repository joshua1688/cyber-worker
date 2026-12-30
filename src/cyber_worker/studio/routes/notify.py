"""设置 › 推送：通知渠道（机器人）的列表、添加、管理（订阅的事件、是否接收消息）、测试、删除。

非密钥配置写 config.toml 的 [notify.<id>]（platform / name / events / inbound / target 及非密钥字段）；
密钥字段只写 .env 的 NOTIFY_<ID>_<FIELD>，不回传页面、不进日志。"""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import suppress
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.automation.media import captures
from cyber_worker.config import delete_section, save_env, save_value
from cyber_worker.engine.notify import Bot, Notifier
from cyber_worker.engine.ports.notify import ASK, DONE, FAILED, KINDS, LIVE, RECORDING, REVIEW, Notice, NotifyError
from cyber_worker.infra.notify import platforms
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/notify")

DEFAULT_EVENTS = (ASK, REVIEW, DONE, FAILED)
FAILED_SHOW = 24 * 3600   # 设置页显示「最近没发出去」多久
ERRORS_MAX = 1 << 20      # 发送失败记录最多留多大（超过只留后一半）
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
    ch = platforms.build(p.id, values, str(sec.get("target", "")),
                         on_bind=lambda target, bid=bot_id: _set_section(st.app, bid, "target", target))
    root = st.app.config.paths.user_data / "captures"  # 发来的图存进图片库，助手用截图编号看
    ch.keep_image = lambda data, ext: captures.save(root, data, ext, "chat")
    ch.split_video = lambda path, limit, progress=None: split_for(st, path, limit, progress)
    return ch


SPLIT_CMD = ["-m", "cyber_worker.automation.media.split_video"]  # 大视频切段的子进程入口
SPLIT_TIMEOUT = 1800  # 切一个视频最多等多久（秒）


def split_for(st, path: str, limit: int, progress=None) -> list[str]:
    """大视频按说完的话切成几段（每段在 limit 字节内），回几段的路径；切不了回空（渠道照旧说太大）。
    在子进程里识别、问模型、重新编码（PyAV 只在子进程里用）；几段放在 user_data/tmp 下，发完由渠道删掉。
    progress(百分比, 小字, 还要几秒或 None)：子进程报的进度（聊天里那条「切成几段」的进度条）。"""
    import subprocess
    import sys
    import uuid
    live = st.live
    out = st.app.config.paths.user_data / "tmp" / f"split-{uuid.uuid4().hex[:8]}"
    env = None
    with suppress(Exception):
        extra = live.llm_env() if callable(getattr(live, "llm_env", None)) else None
        env = {**os.environ, **extra} if extra else None
    models = getattr(live, "speech_models", None)
    cmd = [sys.executable, *SPLIT_CMD, path, str(out), str(limit), *([str(models)] if models else [])]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
    except OSError:
        return []
    timer = threading.Timer(SPLIT_TIMEOUT, proc.kill)  # 切太久：结束子进程，照旧说太大
    timer.start()
    done: dict = {}
    try:
        for line in proc.stdout or ():
            if not line.startswith("@cw "):
                continue
            with suppress(ValueError):
                ev = json.loads(line[4:])
                if ev.get("progress") and progress is not None:
                    p = ev["progress"]
                    with suppress(Exception):
                        progress(p.get("pct"), str(p.get("text") or ""), p.get("eta"))
                if "done" in ev:
                    done = ev.get("done") or {}
        proc.wait()
    finally:
        timer.cancel()
    return [p for p in done.get("pieces") or [] if Path(p).is_file()]


def notifier(st) -> Notifier:
    return st.notifier


def kept(st, bot_id: str) -> tuple[dict, dict[str, str]]:
    """删之前存一份：这一段配置和它的密钥（撤销用）。"""
    sec = _sec(st, bot_id)
    try:
        fields = platforms.platform(sec.get("platform", "")).fields
    except NotifyError:
        fields = ()
    return dict(sec), {f.key: _read_env(st.app, _env_name(bot_id, f.key)) for f in fields if f.secret}


def put_back(st, bot_id: str, sec: dict, secrets: dict[str, str]) -> None:
    """撤销删除：配置、密钥写回去，重新接上。"""
    for k, v in sec.items():
        _set_section(st.app, bot_id, k, v)
    for k, v in secrets.items():
        save_env(_env_file(st.app), _env_name(bot_id, k), v)
    try:
        ch = _channel(st, bot_id, sec)
    except NotifyError as e:
        st.notify_errors[bot_id] = str(e)
        return
    notifier(st).put(Bot(bot_id, str(sec.get("name", "")), ch, _events(sec), bool(sec.get("inbound", True)),
                          _source(sec)))


def _source(sec: dict) -> str:
    """助手窗里「来自 X」写的平台名（Telegram、飞书）：不是你给机器人起的名字。"""
    try:
        return platforms.platform(str(sec.get("platform", ""))).name
    except NotifyError:
        return ""


def load_all(st) -> None:
    """工作室启动：读出配置里的机器人，接进分发器（连不上的照样列出来，状态显示错误）。"""
    for bot_id, sec in _sections(st.app).items():
        try:
            ch = _channel(st, bot_id, sec)
        except NotifyError as e:
            st.notify_errors[bot_id] = str(e)
            continue
        notifier(st).put(Bot(bot_id, str(sec.get("name", "")), ch, _events(sec), bool(sec.get("inbound", True)),
                          _source(sec)))


def failed(st, bot_id: str, msg: str) -> None:
    """推送没发出去（整条或其中几个视频 / 文件）：记在内存里给设置页看，再追加一行到 user_data/notify/errors.jsonl。"""
    st.notify_errors[bot_id] = msg
    if not hasattr(st, "notify_failed"):
        st.notify_failed = {}
    st.notify_failed[bot_id] = (time.time(), msg)
    with suppress(OSError):
        log = Path(st.user_data) / "notify" / "errors.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > ERRORS_MAX:
            log.write_bytes(log.read_bytes()[-ERRORS_MAX // 2:].split(b"\n", 1)[-1])
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "bot": bot_id, "error": msg},
                               ensure_ascii=False) + "\n")


def _recent_failure(st, bot_id: str) -> str:
    at, msg = getattr(st, "notify_failed", {}).get(bot_id, (0, ""))
    return f"{time.strftime('%H:%M', time.localtime(at))} 有没发出去的：{msg}" if msg and time.time() - at < FAILED_SHOW else ""


def _bot_dict(st, bot_id: str, sec: dict) -> dict:
    p = platforms.platform(sec.get("platform", "webhook"))
    bot = notifier(st).bots.get(bot_id)
    state, note = bot.channel.state if bot else ("error", st.notify_errors.get(bot_id, "没接上"))
    if bot and bot_id in st.notify_errors and state != "connected":
        state, note = "error", st.notify_errors[bot_id]
    return {"id": bot_id, "platform": p.id, "name": str(sec.get("name") or p.name), "two_way": p.two_way,
            "events": sorted(_events(sec)), "inbound": bool(sec.get("inbound", True)), "state": state, "note": note,
            "failed": _recent_failure(st, bot_id) if state == "connected" else ""}


def payload(st) -> dict:
    return {
        "platforms": [platforms.to_dict(p) for p in platforms.PLATFORMS],
        "kinds": [{"id": k, "title": t, "two_way": a, "push_only": b} for k, (t, a, b) in KIND_TEXT.items()],
        "bots": [_bot_dict(st, bid, sec) for bid, sec in _sections(st.app).items()],
        "sending": bool(getattr(st.notifier, "sending", lambda: False)()),  # 还在发（重启脚本等它发完）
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
    notifier(st).put(Bot(bot_id, body.name.strip() or p.name, ch, set(DEFAULT_EVENTS), p.two_way, p.name))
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
