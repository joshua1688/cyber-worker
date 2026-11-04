"""大模型客户端：兼容 OpenAI 的 /v1/chat/completions（Ollama、LM Studio、vLLM、llama.cpp server、云端厂商）。

只用标准库发请求，不加依赖。不发 response_format 之类各家支持不一的字段：要 JSON 由提示词要求、engine/llm.ask_json 解析。
"""

from __future__ import annotations

import json
import os
import re
import socket
import urllib.error
import urllib.request

from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable, Message

# 千问等会先写一段思考：<think>…</think>。有的服务把开头的 <think> 放进了提示词模板，回答里只剩结尾的 </think>
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_THINK_TAIL = re.compile(r"^.*?</think>", re.S | re.I)


def strip_think(text: str) -> str:
    text = _THINK.sub("", text)
    text = _THINK_TAIL.sub("", text)
    return text.strip()


class OpenAICompatLLM:
    def __init__(self, base_url: str, model: str, *, api_key: str | None = None, timeout: float = 60) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.quick = True  # 不写思考过程

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        url = f"{self.base_url}{path}"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:  # 连上了，服务说不行
            detail = e.read().decode("utf-8", "replace")[:300]
            raise LLMError(f"大模型服务报错（{e.code}）：{detail}", e.code) from e
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
            reason = getattr(e, "reason", e)
            raise LLMUnavailable(f"连不上大模型（{self.base_url}）：{reason}") from e
        try:
            return json.loads(raw)
        except ValueError as e:
            raise LLMError(f"大模型回的不是 JSON：{raw[:200]!r}") from e

    def chat(self, messages: list[Message], *, max_tokens: int | None = None,
             temperature: float | None = None, think: bool = False) -> str:
        if not self.model:
            raise LLMError("还没选模型：在 config.toml 的 [llm] 里填 model")
        body: dict = {"model": self.model, "messages": [{"role": m.role, "content": m.content} for m in messages]}
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if temperature is not None:
            body["temperature"] = temperature
        data = self._ask(body, think)
        try:
            content = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"大模型回的内容读不懂：{str(data)[:200]}") from e
        return strip_think(content)

    def _ask(self, body: dict, think: bool = False) -> dict:
        """没要求思考就请模型别写思考过程（同一个回答快 3 倍多，实测 2.6 秒 → 0.7 秒）。不认这个字段的服务报错就不再带。"""
        if think or not self.quick:
            return self._request("POST", "/chat/completions", body)
        try:
            return self._request("POST", "/chat/completions", {**body, "chat_template_kwargs": {"enable_thinking": False}})
        except LLMError as e:
            if e.status not in (400, 422):
                raise
            self.quick = False
            return self._request("POST", "/chat/completions", body)

    def models(self) -> list[str]:
        """服务上有哪些模型（设置里选模型用）。"""
        data = self._request("GET", "/models")
        try:
            return [m["id"] for m in data["data"]]
        except (KeyError, TypeError) as e:
            raise LLMError(f"模型列表读不懂：{str(data)[:200]}") from e


def api_key(env_file: str | os.PathLike = ".env") -> str | None:
    """LLM_API_KEY：先看环境变量，再看 .env（只认这一项，其余行不管）。本地模型一般不用。"""
    if os.environ.get("LLM_API_KEY"):
        return os.environ["LLM_API_KEY"]
    try:
        with open(env_file, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key.strip() == "LLM_API_KEY":
            return value.split("#", 1)[0].strip().strip("'\"") or None
    return None


def from_config(cfg, env_file: str | os.PathLike = ".env") -> OpenAICompatLLM:
    """按 config.toml 的 [llm] 建客户端（不连网，用到时才连）。"""
    return OpenAICompatLLM(cfg.base_url, cfg.model, api_key=api_key(env_file), timeout=cfg.timeout)
