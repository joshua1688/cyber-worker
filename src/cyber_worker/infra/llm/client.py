"""大模型客户端：兼容 OpenAI 的 /v1/chat/completions（Ollama、LM Studio、vLLM、llama.cpp server、云端厂商）。

只用标准库发请求，不加依赖。不发 response_format 之类各家支持不一的字段：要 JSON 由提示词要求、engine/llm.ask_json 解析。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable, Message

MAX_THINK = 150.0  # 一次回答最多写多久（50 token/秒 约 7500 个）：再久多半是想绕了
MAX_QUICK = 40.0  # 不写思考时的回答只有几百字（实测 3 秒）：写这么久多半是在原地打转，停下重问

# 千问等会先写一段思考：<think>…</think>。有的服务把开头的 <think> 放进了提示词模板，回答里只剩结尾的 </think>
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_THINK_TAIL = re.compile(r"^.*?</think>", re.S | re.I)


def strip_think(text: str) -> str:
    text = _THINK.sub("", text)
    text = _THINK_TAIL.sub("", text)
    return text.strip()


def _whole_answer(raw: bytes, calls: dict[int, dict] | None = None) -> str:
    try:
        message = json.loads(raw)["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise LLMError(f"大模型回的内容读不懂：{raw[:200]!r}") from e
    if calls is not None:
        for i, call in enumerate(message.get("tool_calls") or []):
            fn = call.get("function") or {}
            calls[i] = {"name": fn.get("name", ""), "arguments": fn.get("arguments", "")}
    return message.get("content") or ""


def _delta(payload: bytes, calls: dict[int, dict] | None = None) -> str:
    try:
        delta = json.loads(payload)["choices"][0]["delta"]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""  # 有的服务夹着用量之类的块，跳过
    if calls is not None:
        for call in delta.get("tool_calls") or []:
            got = calls.setdefault(int(call.get("index", 0)), {"name": "", "arguments": ""})
            fn = call.get("function") or {}
            got["name"] += fn.get("name") or ""
            got["arguments"] += fn.get("arguments") or ""
    return delta.get("content") or ""


WRITTEN_END = "</tool_call>"


def _written_call(text: str) -> tuple[str, dict] | None:
    """回答里写着的第一段 {"tool": …, "args": {…}}：变成（工具名, 参数），think / note 放进参数里，和原生调用一样。"""
    start = text.find("{")
    while start != -1:
        try:
            got, _ = json.JSONDecoder().raw_decode(text[start:])
        except ValueError:
            start = text.find("{", start + 1)
            continue
        if isinstance(got, dict) and isinstance(got.get("tool"), str):
            args = got.get("args") if isinstance(got.get("args"), dict) else {}
            extra = {k: got[k] for k in ("think", "note") if k in got}
            return got["tool"], {**args, **extra}
        start = text.find("{", start + 1)
    return None


class OpenAICompatLLM:
    def __init__(self, base_url: str, model: str, *, api_key: str | None = None, timeout: float = 60) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout  # 多久没有一点动静算断线：模型还在写就一直等，只受 MAX_THINK 限制
        self.quick = True  # 不写思考过程
        self.tools_ok = True  # 服务支持原生 tool calling；不支持时第一次报错就记下来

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
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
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
        return strip_think(self._ask(body, think))

    def _ask(self, body: dict, think: bool = False) -> str:
        """没要求思考就请模型别写思考过程（同一个回答快 3 倍多，实测 2.6 秒 → 0.7 秒）。不认这个字段的服务报错就不再带。"""
        if think or not self.quick:
            return self._stream(body)  # 要想，或服务不认「别想」：可能会想很久
        try:
            return self._stream({**body, "chat_template_kwargs": {"enable_thinking": False}}, limit=MAX_QUICK)
        except LLMError as e:
            if e.status not in (400, 422):
                raise
            self.quick = False
            return self._stream(body)

    def chat_tool(self, messages: list[Message], tools: list[dict], *, temperature: float | None = None,
                  think: bool = False) -> tuple[str, dict] | None:
        """原生 tool calling：tools 是 OpenAI 格式的工具定义，模型必须调一个。返回（工具名, 参数）；没调工具返回 None。
        服务不支持（报 400 / 422 / 500）就记下来，以后不再试，调用方退回让模型写 JSON。"""
        if not self.model:
            raise LLMError("还没选模型：在 config.toml 的 [llm] 里填 model")
        if not self.tools_ok:
            return None
        body: dict = {"model": self.model, "messages": [{"role": m.role, "content": m.content} for m in messages],
                      "tools": tools, "tool_choice": "required"}
        if temperature is not None:
            body["temperature"] = temperature
        if not think and self.quick:
            body["chat_template_kwargs"] = {"enable_thinking": False}
        calls: dict[int, dict] = {}
        try:
            text = self._stream(body, calls, limit=MAX_QUICK if not think and self.quick else MAX_THINK)
        except LLMError as e:
            if e.status in (400, 422, 500, 501):
                self.tools_ok = False
                return None
            raise
        if not calls:
            return _written_call(strip_think(text))  # 模型把调用写成了字（服务没认出来）：照字面读
        first = calls[min(calls)]
        try:
            args = json.loads(first.get("arguments") or "{}")
        except ValueError:
            args = None
        return (first.get("name", ""), args if isinstance(args, dict) else {"_bad": first.get("arguments", "")})

    def _stream(self, body: dict, calls: dict[int, dict] | None = None, limit: float | None = None) -> str:
        """边写边收：本地模型想得久是常事，只要还在写就不算断线。服务不支持流式就按整段读。
        calls：给了就把工具调用（名字、一段段的参数）收进去。"""
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data = json.dumps({**body, "stream": True}, ensure_ascii=False).encode()
        req = urllib.request.Request(f"{self.base_url}/chat/completions", data=data, headers=headers, method="POST")
        began = time.monotonic()
        parts: list[str] = []
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if "event-stream" not in resp.headers.get("Content-Type", ""):
                    return _whole_answer(resp.read(), calls)
                for line in resp:
                    cap = MAX_THINK if limit is None else limit
                    if time.monotonic() - began > cap:
                        tail = "".join(parts)[-600:] + "".join(c.get("arguments", "") for c in (calls or {}).values())[-600:]
                        raise LLMTooLong(f"模型想了 {cap:.0f} 秒还没想完", tail)
                    if not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == b"[DONE]":
                        break
                    parts.append(_delta(payload, calls))
                    if calls is not None and not calls and WRITTEN_END in parts[-1] and _written_call("".join(parts)):
                        break  # 把调用写成了字，写完一遍还会接着重复写：读到一遍就够了
                    if not calls and "}" in parts[-1] and _answered_then_more("".join(parts)):
                        break  # 回答写完了还在接着写（复读同一段、一直写「}」）：收下写完的那一个
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise LLMError(f"大模型服务报错（{e.code}）：{detail}", e.code) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, TimeoutError):  # socket.timeout 也是它
                raise LLMUnavailable(f"大模型 {self.timeout:.0f} 秒没有动静（{self.base_url}）") from e
            raise LLMUnavailable(f"连不上大模型（{self.base_url}）：{reason}") from e
        return "".join(parts)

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


def _answered_then_more(text: str) -> bool:
    """想完以后已经写出一个完整的 JSON 对象，后面又接着写了别的字：本地模型复读时会这样，一直写到超时。"""
    if "<think>" in text:
        if "</think>" not in text:
            return False
        text = text.split("</think>", 1)[1]
    start = text.find("{")
    if start < 0:
        return False
    depth, quoted, escaped = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if quoted:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                quoted = False
            continue
        if c == '"':
            quoted = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return bool(text[i + 1:].strip())
    return False
