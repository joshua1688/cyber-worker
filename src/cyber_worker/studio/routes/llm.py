"""设置 › 模型服务：选服务商、登录（订阅）或填地址（本地）、密钥（云端），自动连上、自动选模型。

地址、模型写回 config.toml 的 [llm]；密钥只写进 .env 的 LLM_API_KEY（和 config.toml 放在一起），不回传给页面。
订阅的账号由官方程序自己保存（infra/llm/subscription），这里只查状态、开始登录、退出。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cyber_worker.config import save_env, save_value
from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable
from cyber_worker.infra.llm import allowance, providers, subscription, token_usage
from cyber_worker.infra.llm.build import from_config
from cyber_worker.infra.llm.client import OpenAICompatLLM, api_key
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/llm")

CHECK_TIMEOUT = 10  # 「已连上」要快：连不上 10 秒就说
KEY = "LLM_API_KEY"
KNOWN = "llm_known.json"  # 每家服务商最后一次连通的地址和模型：切走再切回来还用它


def _known_file(st) -> Path:
    return st.user_data / KNOWN


def _known(st) -> dict:
    try:
        data = json.loads(_known_file(st).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _remember(st) -> None:
    """连通了才记：连不上的地址不值得留。"""
    cfg = st.app.config.llm
    data = _known(st)
    data[providers.get(cfg.provider).id] = {"base_url": cfg.base_url, "model": cfg.model}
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
            last = _known(st).get(p.id) or {}  # 这家连通过就用当时的地址和模型，否则用默认地址、模型重新选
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
    if body.model is not None:
        _save(app, "model", body.model.strip())
        known = _known(st).get(providers.get(app.config.llm.provider).id)
        if known and known.get("base_url") == app.config.llm.base_url:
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


def _plain(e: Exception, cloud: bool) -> str:
    if isinstance(e, LLMUnavailable):
        return "连不上：检查地址和端口对不对，以及那台机器上的模型服务开着没有" if not cloud \
            else "连不上：检查网络"
    if isinstance(e, LLMError) and e.status in (401, 403):
        return "API 密钥不对：重新复制一遍贴进来"
    return str(e)


def _account(st, p) -> dict:
    """订阅：查登录状态（不连模型，几秒内答），登好了列模型。"""
    app = st.app
    start = time.monotonic()
    acct = subscription.account(p.id)
    if acct["state"] != "in":
        return {"ok": False, "need_login": True, "account": acct, "error": acct["note"], "models": []}
    models = app.llm.models() if app.llm is not None and hasattr(app.llm, "models") else []
    cfg = app.config.llm
    if models and cfg.model not in models:
        _save(app, "model", models[0])
        _rebuild(app)
    _remember(st)
    return {"ok": True, "ms": int((time.monotonic() - start) * 1000), "account": acct, "models": models,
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
    """连一下：列出模型（花了多久），没选模型或选的不在了就自动选第一个。订阅看登录了没有。"""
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
    start = time.monotonic()
    try:
        models = providers.usable(p, client.models())
    except (LLMUnavailable, LLMError) as e:
        known = isinstance(e, LLMError) and e.status not in (401, 403) and p.models
        if not known:
            return {"ok": False, "error": _plain(e, p.kind == "cloud"), "models": []}
        models = list(p.models)  # 这家不给列模型：用常用的几个
    ms = int((time.monotonic() - start) * 1000)
    if models and cfg.model not in models:
        _save(app, "model", models[0])
        _rebuild(app)
    _remember(st)
    return {"ok": True, "ms": ms, "models": models, "model": app.config.llm.model}
