"""设置 › 模型服务：选服务商、登录（订阅）或填地址（本地）、密钥（云端），自动连上、自动选模型。

地址、模型写回 config.toml 的 [llm]；密钥只写进 .env 的 LLM_API_KEY（和 config.toml 放在一起），不回传给页面。
订阅的账号由官方程序自己保存（infra/llm/subscription），这里只查状态、开始登录、退出。
"""

from __future__ import annotations

import errno
import ipaddress
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cyber_worker.config import save_env, save_value
from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable
from cyber_worker.infra.llm import allowance, providers, sight, subscription, token_usage
from cyber_worker.infra.llm.build import from_config
from cyber_worker.infra.llm.client import OpenAICompatLLM, api_key
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/llm")

CHECK_TIMEOUT = 10  # 「已连上」要快：连不上 10 秒就说
PERMIT_WAIT = 20.0  # 秒：系统拦着（正在问用户能不能访问本地网络）时，接着试这么久
PERMIT_EVERY = 1.0
KEY = "LLM_API_KEY"
KNOWN = "llm_known.json"  # 每家服务商最后一次连通的地址和模型，没连通过的是填过的地址：切走再切回来还用它


def _known_file(st) -> Path:
    return st.user_data / KNOWN


def _known(st) -> dict:
    try:
        data = json.loads(_known_file(st).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _remember(st, typed: bool = False) -> None:
    """记下这一家现在的地址和模型。typed = 刚填的、还没连过：连通过的那个更值得留，不盖掉它。"""
    cfg = st.app.config.llm
    data = _known(st)
    if typed and (data.get(providers.get(cfg.provider).id) or {}).get("model"):
        return
    data[providers.get(cfg.provider).id] = {"base_url": cfg.base_url, "model": "" if typed else cfg.model}
    path = _known_file(st)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _env_file(app) -> Path:
    return (app.config_path.parent if app.config_path else Path(".")) / ".env"


def _key(app) -> str | None:
    return api_key(_env_file(app))


def _rebuild(app) -> None:
    """改了以后立即生效：换一个新的客户端（用到时才连）。"""
    app.llm = from_config(app.config.llm, _env_file(app))


def _save(app, key: str, value: str) -> None:
    setattr(app.config.llm, key, value)
    if app.config_path is not None:
        save_value(app.config_path, "llm", key, value)


def _usage_file(app) -> Path:
    return app.config.paths.user_data / "state.db"


def payload(app) -> dict:
    cfg = app.config.llm
    key = _key(app)
    return {
        "providers": [p.to_dict() for p in providers.PROVIDERS],
        "provider": providers.get(cfg.provider).id,
        "base_url": cfg.base_url,
        "model": cfg.model,
        "has_key": bool(key),
        "key_tail": key[-4:] if key and len(key) > 8 else "",
        "used": token_usage.totals(_usage_file(app)),
    }


@router.get("")
def get_llm(request: Request):
    return payload(studio(request).app)


class LLMPatch(BaseModel):
    provider: str | None = None
    base_url: str | None = Field(None, max_length=500)
    api_key: str | None = Field(None, max_length=500)  # 空字符串 = 删掉
    model: str | None = Field(None, max_length=200)


@router.patch("")
def update(body: LLMPatch, request: Request):
    st = studio(request)
    app = st.app
    if body.provider is not None:
        if body.provider not in providers.BY_ID:
            raise HTTPException(400, "没有这个服务商")
        p = providers.BY_ID[body.provider]
        if p.id != providers.get(app.config.llm.provider).id:
            last = _known(st).get(p.id) or {}  # 这家用过就用当时的地址和模型，否则用默认地址、模型重新选
            _save(app, "provider", p.id)
            _save(app, "base_url", str(last.get("base_url") or p.base_url) if p.kind != "subscription" else p.base_url)
            _save(app, "model", str(last.get("model") or ""))
    if body.base_url is not None and providers.get(app.config.llm.provider).kind != "subscription":
        url = body.base_url.strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise HTTPException(400, "API 地址要以 http:// 或 https:// 开头")
        if "#" in url:
            raise HTTPException(400, "API 地址里不能有 #")
        _save(app, "base_url", url)
        _remember(st, typed=True)
    if body.model is not None:
        _save(app, "model", body.model.strip())
        known = _known(st).get(providers.get(app.config.llm.provider).id)
        if known and known.get("model") and known.get("base_url") == app.config.llm.base_url:
            _remember(st)  # 同一个连通的地址上换了模型
    if body.api_key is not None:
        key = body.api_key.strip()
        if any(c in key for c in "\n\r #"):
            raise HTTPException(400, "API 密钥里不能有空格或换行")
        save_env(_env_file(app), KEY, key)
    _rebuild(app)
    data = payload(app)
    st.hub.publish({"type": "llm", **data})  # 另一个标签页也跟着变
    return data


def _on_lan(url: str) -> bool:
    """地址在局域网的另一台机器上：系统可能要用户先允许「本地网络」才连得上。"""
    try:
        ip = ipaddress.ip_address(urlsplit(url).hostname or "")
    except ValueError:
        return False
    return ip.is_private and not ip.is_loopback


def _blocked(e: BaseException | None, url: str) -> bool:
    """被系统的「本地网络」权限拦下了：macOS 直接说没有路；那台电脑没开是主机关着或超时，两种分得开。"""
    while e is not None:
        if isinstance(reason := getattr(e, "reason", e), OSError) and reason.errno == errno.EHOSTUNREACH:
            return sys.platform == "darwin" and _on_lan(url)
        e = e.__cause__
    return False


def _ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


def _models(client, url: str, current) -> tuple[list[str], int]:
    """列出模型。第一次访问别的电脑时系统会先拦下来问用户：接着试，点了允许就连上；地址改了就不试了。
    第二个是连上那一次用了多少毫秒，等用户点允许的时间不算。"""
    until = time.monotonic() + PERMIT_WAIT
    while True:
        start = time.monotonic()
        try:
            return client.models(), _ms(start)
        except LLMUnavailable as e:
            if not _blocked(e, url) or time.monotonic() > until or current() != url:
                raise
        time.sleep(PERMIT_EVERY)


def _plain(e: Exception, cloud: bool, url: str = "") -> str:
    if isinstance(e, LLMUnavailable):
        if cloud:
            return "连不上：检查网络"
        if _blocked(e, url):
            return "连不上，去系统设置里允许「本地网络」"
        return "连不上，看看那台电脑的模型开着没有" if _on_lan(url) else "连不上，看看模型开着没有、地址对不对"
    if isinstance(e, LLMError) and e.status in (401, 403):
        return "API 密钥不对：重新复制一遍贴进来"
    return str(e)


def _account(st, p) -> dict:
    """订阅：查登录状态（不连模型，几秒内答），登好了列模型。"""
    app, start = st.app, time.monotonic()
    acct = subscription.account(p.id)
    if acct["state"] != "in":
        return {"ok": False, "need_login": True, "account": acct, "error": acct["note"], "models": []}
    models = app.llm.models() if app.llm is not None and hasattr(app.llm, "models") else []
    cfg = app.config.llm
    if models and cfg.model not in models:
        _save(app, "model", models[0])
        _rebuild(app)
    _remember(st)
    return {"ok": True, "ms": _ms(start), "account": acct, "models": models,
            "model": app.config.llm.model}


@router.get("/usage")
def usage() -> dict[str, list[dict]]:
    """每家订阅还剩多少用量；没登录、读不到的是空的。"""
    return allowance.every()


@router.get("/balance")
def balance(request: Request) -> dict:
    """选中的那家云端账户的余额：官方给查的才有。"""
    app = studio(request).app
    return {"balance": token_usage.balance(providers.get(app.config.llm.provider).id, _key(app))}


@router.post("/login")
def login(request: Request):
    """开始登录选中的那家订阅：官方程序打开浏览器，页面隔一会儿查一次 /check。"""
    app = studio(request).app
    p = providers.get(app.config.llm.provider)
    if p.kind != "subscription":
        raise HTTPException(400, "先在服务商里选一家订阅")
    try:
        subscription.login(p.id)
        allowance.forget(p.id)
    except RuntimeError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@router.post("/logout")
def logout(request: Request):
    st = studio(request)
    p = providers.get(st.app.config.llm.provider)
    if p.kind != "subscription":
        raise HTTPException(400, "现在选的不是订阅")
    subscription.logout(p.id)
    allowance.forget(p.id)
    return _account(st, p)


@router.post("/check")
def check(request: Request):
    """连一下：列出模型，没选模型或选的不在了就自动选第一个。订阅看登录了没有。"""
    st = studio(request)
    app = st.app
    cfg = app.config.llm
    p = providers.get(cfg.provider)
    if p.kind == "subscription":
        return _account(st, p)
    key = _key(app)
    if p.kind == "cloud" and not key:
        return {"ok": False, "need_key": True, "error": "填上 API 密钥就会自动连", "models": []}
    client = OpenAICompatLLM(cfg.base_url, cfg.model, api_key=key, timeout=CHECK_TIMEOUT)
    url, start = cfg.base_url, time.monotonic()
    try:
        found, ms = _models(client, url, lambda: app.config.llm.base_url)
        models = providers.usable(p, found)
    except (LLMUnavailable, LLMError) as e:
        known = isinstance(e, LLMError) and e.status not in (401, 403) and p.models
        if not known:
            return {"ok": False, "error": _plain(e, p.kind == "cloud", url), "models": []}
        models, ms = list(p.models), _ms(start)  # 这家不给列模型：用常用的几个
    if app.config.llm.base_url != url:  # 等的时候换了别的地址：那边自己会连
        return {"ok": False, "error": "地址换了，连的是新的那个", "models": []}
    if models and cfg.model not in models:
        _save(app, "model", models[0])
        _rebuild(app)
    _remember(st)
    return {"ok": True, "ms": ms, "models": models, "model": app.config.llm.model}


@router.post("/sight")
def can_see(request: Request) -> dict:
    """接上的模型能不能看图（null = 没试出来）。会员登录的两家都能看，不花这次用量。"""
    app = studio(request).app
    if providers.get(app.config.llm.provider).kind == "subscription":
        return {"sees": True}
    return {"sees": sight.sees(app.llm) if app.llm is not None else None}
