"""设置 › 模型服务：选服务商、填地址（本地）或密钥（云端），自动连上、自动选模型。

地址、模型写回 config.toml 的 [llm]；密钥只写进 .env 的 LLM_API_KEY（和 config.toml 放在一起），不回传给页面。
"""

from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cyber_worker.config import save_env, save_value
from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable
from cyber_worker.infra.llm import providers
from cyber_worker.infra.llm.client import OpenAICompatLLM, api_key
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/llm")

CHECK_TIMEOUT = 10  # 「已连上」要快：连不上 10 秒就说
KEY = "LLM_API_KEY"


def _env_file(app) -> Path:
    return (app.config_path.parent if app.config_path else Path(".")) / ".env"


def _key(app) -> str | None:
    return api_key(_env_file(app))


def _rebuild(app) -> None:
    """改了以后立即生效：换一个新的客户端（用到时才连）。"""
    cfg = app.config.llm
    app.llm = OpenAICompatLLM(cfg.base_url, cfg.model, api_key=_key(app), timeout=cfg.timeout)


def _save(app, key: str, value: str) -> None:
    setattr(app.config.llm, key, value)
    if app.config_path is not None:
        save_value(app.config_path, "llm", key, value)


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
            _save(app, "provider", p.id)
            _save(app, "base_url", p.base_url)  # 换服务商：地址换成那家的默认地址，模型重新选
            _save(app, "model", "")
    if body.base_url is not None:
        url = body.base_url.strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise HTTPException(400, "API 地址要以 http:// 或 https:// 开头")
        if "#" in url:
            raise HTTPException(400, "API 地址里不能有 #")
        _save(app, "base_url", url)
    if body.model is not None:
        _save(app, "model", body.model.strip())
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


@router.post("/check")
def check(request: Request):
    """连一下：列出模型（花了多久），没选模型或选的不在了就自动选第一个。"""
    st = studio(request)
    app = st.app
    cfg = app.config.llm
    p = providers.get(cfg.provider)
    key = _key(app)
    if p.kind == "cloud" and not key:
        return {"ok": False, "need_key": True, "error": "填上 API 密钥就会自动连", "models": []}
    client = OpenAICompatLLM(cfg.base_url, cfg.model, api_key=key, timeout=CHECK_TIMEOUT)
    start = time.monotonic()
    try:
        models = client.models()
    except (LLMUnavailable, LLMError) as e:
        known = isinstance(e, LLMError) and e.status not in (401, 403) and p.models
        if not known:
            return {"ok": False, "error": _plain(e, p.kind == "cloud"), "models": []}
        models = list(p.models)  # 这家不给列模型：用常用的几个
    ms = int((time.monotonic() - start) * 1000)
    if models and cfg.model not in models:
        _save(app, "model", models[0])
        _rebuild(app)
    return {"ok": True, "ms": ms, "models": models, "model": app.config.llm.model}
