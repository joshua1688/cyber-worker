"""建模型客户端的唯一地方：按 设置 › 模型服务 选的那一家建对应的适配器。

工作室、命令行、子进程（游戏、自动剪辑）都从这里建，别处不要自己 new 客户端。
子进程拿不到 config.toml，父进程把选的那一家放进环境变量（env_of），子进程用 from_env 建同一个。
"""

from __future__ import annotations

import os

from cyber_worker.infra.llm import providers, token_usage
from cyber_worker.infra.llm.client import OpenAICompatLLM, api_key
from cyber_worker.infra.llm.subscription import CHATGPT, CLAUDE, is_subscription


def make(provider: str, base_url: str, model: str, *, key: str | None = None, timeout: float = 60, effort: str = ""):
    if provider == CLAUDE:
        from cyber_worker.infra.llm.claude_sub import ClaudeSubscription
        return ClaudeSubscription(model, timeout)
    if provider == CHATGPT:
        from cyber_worker.infra.llm.codex_sub import CodexSubscription
        return CodexSubscription(model, timeout)
    llm = OpenAICompatLLM(base_url, model, api_key=key, timeout=timeout, effort=effort)
    llm.provider = provider
    llm.suggest = next(iter(providers.get(provider).prefer), "")
    return llm


def from_config(cfg, env_file: str | os.PathLike = ".env"):
    """按 config.toml 的 [llm] 建（不连网，用到时才连）。订阅不用密钥。"""
    key = None if is_subscription(cfg.provider) else api_key(env_file)
    return make(cfg.provider, cfg.base_url, cfg.model, key=key, timeout=cfg.timeout,
                effort=getattr(cfg, "reasoning_effort", ""))


def env_of(llm, provider: str) -> dict | None:
    """交给子进程的环境变量；没配模型就 None。"""
    if llm is None or not llm.model:
        return None
    return {"CW_LLM_PROVIDER": provider, "CW_LLM_URL": llm.base_url, "CW_LLM_MODEL": llm.model,
            "CW_LLM_KEY": llm.api_key or "", **token_usage.file_for_child()}


def from_env():
    """子进程里按父进程给的环境变量建；没给就 None。"""
    provider = os.environ.get("CW_LLM_PROVIDER", "")
    model = os.environ.get("CW_LLM_MODEL", "")
    url = os.environ.get("CW_LLM_URL", "")
    if not model or (not url and not is_subscription(provider)):
        return None
    token_usage.write_to_parents()
    return make(provider, url, model, key=os.environ.get("CW_LLM_KEY") or None)
