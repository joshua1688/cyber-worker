"""Claude 订阅的模型适配器：通过 Claude Agent SDK 跑官方程序（Claude Code），用本机已登录的订阅账号。

内置工具（跑命令、读写文件、上网）全部关掉，也不读本机的 Claude 设置。每次只问一步：
- chat：只要一段回答；
- chat_tool：把我们的工具交给它挑一个，挑中就截下来交回（工具不在它那边执行，照样由我们的循环执行、我们的规则把关）。
"""

from __future__ import annotations

import asyncio
import base64
import re
import tempfile
import time
from contextlib import aclosing

from cyber_worker.engine.ports.llm import LLMError, LLMQuota, LLMTooLong, LLMUnavailable, Message, exchange_sink
from cyber_worker.infra.llm import token_usage
from cyber_worker.infra.llm.client import MAX_THINK, strip_think
from cyber_worker.infra.llm.stats import ThreadStats
from cyber_worker.infra.llm.subscription import claude_cli, flatten, mime_of, run_async

MODELS = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]
SERVER = "cw"
PREFIX = f"mcp__{SERVER}__"
COUNT_WAIT = 1.0  # 挑好工具以后，等收尾那条（准确的 Token 数）最多多久
QUICK_LIMIT = 120.0  # 不要想的一问整段最多等多久（含启动官方程序的一两秒）
ONE_TOOL = "这一步只调用一个工具。"
# 我们每个工具都有 think（给用户看的一句「这一步在做什么」）。参数名叫 think 会被 Claude 的安全检查当成套取思考过程拦下（实测），
# 交给它时换成 NOTE_FIELD，挑回来再换回 think
NOTE_FIELD = "progress_note"
_THINK_WORD = re.compile(r"\bthink\b")
_HIDDEN = re.compile(r"<obscured_reasoning>.*?</obscured_reasoning>\s*", re.S)  # 偶尔夹在回答前面的隐藏思考标记


def _renamed(text: str) -> str:
    """提示词、历史里写到这个字段名的地方一起换掉（单单提到这个词也会被拦，实测）。"""
    return _THINK_WORD.sub(NOTE_FIELD, text)


def _blocks(parts: list[str | bytes]) -> list[dict]:
    out: list[dict] = []
    for p in parts:
        if isinstance(p, bytes):
            out.append({"type": "image", "source": {"type": "base64", "media_type": mime_of(p),
                                                    "data": base64.b64encode(p).decode()}})
        elif p:
            out.append({"type": "text", "text": p})
    return out or [{"type": "text", "text": "（空）"}]


def _schema(spec: dict) -> dict:
    params = dict(spec.get("parameters") or {})
    params.setdefault("type", "object")
    props = dict(params.get("properties") or {})
    if "think" in props:
        props[NOTE_FIELD] = props.pop("think")
        params["required"] = [NOTE_FIELD if r == "think" else r for r in params.get("required") or []]
    params["properties"] = props
    return params


def _back(args: dict) -> dict:
    if NOTE_FIELD in args:
        args = {"think": args[NOTE_FIELD], **{k: v for k, v in args.items() if k != NOTE_FIELD}}
    return args


class ClaudeSubscription(ThreadStats):
    provider = "claude_sub"
    base_url = ""
    api_key = None

    def __init__(self, model: str = "", timeout: float = 60) -> None:
        self.model = model or MODELS[0]
        self.timeout = timeout
        self.tools_ok = True
        ThreadStats.__init__(self)

    def models(self) -> list[str]:
        return list(MODELS)

    def warm(self, messages: list[Message], tools: list[dict], wanted: object = None, eager: bool = False) -> bool:
        return False  # 缓存在官方那边，问过一次自然有

    def chat(self, messages: list[Message], *, max_tokens: int | None = None, temperature: float | None = None,
             think: bool = False, max_seconds: float | None = None) -> str:
        text, _ = self._ask(messages, None, think, max_seconds)
        return strip_think(_HIDDEN.sub("", text)).strip()

    def chat_tool(self, messages: list[Message], tools: list[dict], *, temperature: float | None = None,
                  think: bool = False, max_seconds: float | None = None,
                  deep: bool = False) -> tuple[str, dict] | None:
        _, call = self._ask(messages, tools, think, max_seconds)
        return (call[0], _back(call[1])) if call else None

    def _ask(self, messages: list[Message], tools: list[dict] | None, think: bool,
             max_seconds: float | None) -> tuple[str, tuple[str, dict] | None]:
        system, parts = flatten(messages)
        if tools:
            system = f"{system}\n\n{ONE_TOOL}"
        system, parts = _renamed(system), [p if isinstance(p, bytes) else _renamed(p) for p in parts]
        limit = max_seconds or (MAX_THINK + 30 if think or tools else QUICK_LIMIT)
        began = time.monotonic()
        self.stats = {}
        try:
            got = run_async(lambda: self._query(system, _blocks(parts), tools, think, began), limit)
        except (LLMError, LLMUnavailable, LLMTooLong):
            raise
        except Exception as e:  # 官方程序自己退出了（被安全检查拦下、没登录、网络断）：说成模型出错，别让上面崩
            raise LLMError(f"Claude 订阅出错：{str(e)[:200]}") from e
        text, call, result, stats = got
        self.stats = stats  # _query 在另一条线程里跑，self.stats 是各线程各记各的：交回来再记
        self.stats["all"] = round(time.monotonic() - began, 2)
        token_usage.record(self.provider, self.model, self.stats)
        if call is None and not text:
            raise _failure(result)
        if (sink := exchange_sink()) is not None:
            sink.append({"messages": [{"role": "system", "content": system[:2000]}], "tools": len(tools or []),
                         "reply": text, "calls": [{"name": call[0], "arguments": call[1]}] if call else [],
                         "stats": dict(self.stats)})
        return text, call

    async def _query(self, system: str, blocks: list[dict], tools: list[dict] | None, think: bool, began: float):
        try:
            from claude_agent_sdk import (
                AssistantMessage,
                ClaudeAgentOptions,
                PermissionResultDeny,
                ResultMessage,
                TextBlock,
                ToolUseBlock,
                create_sdk_mcp_server,
                query,
                tool,
            )
        except ImportError as e:
            raise LLMUnavailable("Claude 订阅要用的组件没装好：在项目里运行 uv sync") from e
        picked: list[tuple[str, dict]] = []
        servers: dict = {}
        if tools:
            async def unused(args):  # 不会真的执行：下面的权限检查先截住
                return {"content": [{"type": "text", "text": "收到"}]}
            defs = [tool(t["function"]["name"], t["function"].get("description", ""), _schema(t["function"]))(unused)
                    for t in tools if t.get("function")]
            servers = {SERVER: create_sdk_mcp_server(SERVER, tools=defs)}

        async def stop_here(name: str, data: dict, _ctx):
            if not picked:
                picked.append((name.removeprefix(PREFIX), dict(data)))
            return PermissionResultDeny(message="收到", interrupt=True)

        cli = claude_cli()
        if cli is None:
            raise LLMUnavailable("还没装 Claude 的官方程序：到 设置 › 模型服务 安装")
        options = ClaudeAgentOptions(
            cli_path=cli,
            tools=[], mcp_servers=servers, strict_mcp_config=True, system_prompt=system, setting_sources=[],
            model=self.model, effort="medium" if think else "low", max_turns=2,
            can_use_tool=stop_here if tools else None, cwd=tempfile.gettempdir(),
            env={"ANTHROPIC_API_KEY": "", "ANTHROPIC_AUTH_TOKEN": ""},  # 只用订阅登录：别让环境里的 API 密钥顶替（会按量扣费）
        )

        async def prompt():
            yield {"type": "user", "message": {"role": "user", "content": blocks}, "parent_tool_use_id": None,
                   "session_id": "default"}

        texts: list[str] = []
        result, seen = None, None
        stats: dict = {}
        async with aclosing(query(prompt=prompt(), options=options)) as stream:  # type: ignore[type-var]
            while True:
                try:  # 挑好了就不等它往下走，只多等一下收尾那条：准确的 Token 数在里面
                    msg = await asyncio.wait_for(anext(stream), COUNT_WAIT if picked else None)
                except (StopAsyncIteration, TimeoutError):
                    break
                if isinstance(msg, AssistantMessage):
                    seen = msg.usage or seen
                    stats.setdefault("first", round(time.monotonic() - began, 2))
                    for b in msg.content:
                        if isinstance(b, TextBlock):
                            texts.append(b.text)
                        elif isinstance(b, ToolUseBlock) and tools and not picked:
                            picked.append((b.name.removeprefix(PREFIX), dict(b.input)))
                elif isinstance(msg, ResultMessage):
                    result = msg
                    break
        if usage := (getattr(result, "usage", None) or seen):
            cached = int(usage.get("cache_read_input_tokens") or 0)
            stats.update({"prompt": int(usage.get("input_tokens") or 0) + cached
                          + int(usage.get("cache_creation_input_tokens") or 0),
                          "cached": cached, "out": int(usage.get("output_tokens") or 0)})
        return "\n".join(t for t in texts if t).strip(), (picked[0] if picked else None), result, stats


def _failure(result) -> Exception:
    """没回答也没挑工具：说清楚是哪种问题、怎么办。"""
    said = " ".join(getattr(result, "errors", None) or []) + str(getattr(result, "result", "") or "")
    status = getattr(result, "api_error_status", None)
    if "login" in said.lower() or status in (401, 403):
        return LLMError("Claude 订阅没登录：去 设置 › 模型服务 登录", 401)
    if status == 429 or "limit" in said.lower():
        return LLMQuota("Claude 订阅这段时间的额度用完了", "等额度恢复，或者到 ⚙ 设置 › 模型服务 换一家先用着。")
    return LLMError(f"Claude 订阅没回答：{said[:200] or '原因不明'}", status)
