"""ChatGPT 订阅的模型适配器：跑官方程序 Codex（codex exec），用本机已登录的 ChatGPT 账号。

自带的跑命令、上网、插件等全部关掉，不读本机的 Codex 设置。每次只问一步：
- chat：只要一段回答；
- chat_tool：工具清单放进说明里，用回答格式（JSON Schema）让它只回「挑哪个工具 + 参数」，由我们的循环执行。
"""

from __future__ import annotations

import json
import re
import tempfile
import time
from pathlib import Path

from cyber_worker.engine.ports.llm import LLMBusy, LLMError, LLMQuota, LLMUnavailable, Message, exchange_sink
from cyber_worker.infra.llm import allowance, token_usage
from cyber_worker.infra.llm.client import MAX_THINK, strip_think
from cyber_worker.infra.llm.stats import ThreadStats
from cyber_worker.infra.llm.subscription import CHATGPT, codex_cli, codex_plan, flatten, mime_of, run_process

DEFAULT = "auto"  # 不指定模型：用 Codex 自己的默认
OFF = ("shell_tool", "apps", "browser_use", "browser_use_external", "computer_use", "image_generation", "js_repl",
       "plugins", "multi_agent", "standalone_web_search", "remote_plugin", "goals", "code_mode_host", "in_app_browser",
       "hooks", "shell_snapshot")
QUICK_LIMIT = 120.0
PICK = """# 怎么回答
这一步只挑一个工具。回答只写一个 JSON：tool = 工具名，args = 这个工具的参数（一个 JSON 对象写成字符串）。
第一句就是这个 JSON：不要先说「我来……」，不要用你自带的工具，工具由程序去执行。
# 工具（名字、说明、参数格式）
"""


def _toml(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _catalog(tools: list[dict]) -> str:
    lines = []
    for t in tools:
        f = t.get("function") or {}
        params = json.dumps(f.get("parameters") or {}, ensure_ascii=False)
        lines.append(f"- {f.get('name')}：{f.get('description', '')}\n  参数：{params}")
    return PICK + "\n".join(lines)


def _pick_schema(tools: list[dict]) -> dict:
    names = [t["function"]["name"] for t in tools if t.get("function")]
    return {"type": "object", "additionalProperties": False, "required": ["tool", "args"],
            "properties": {"tool": {"type": "string", "enum": names}, "args": {"type": "string"}}}


def _picked(text: str) -> bool:
    """这一段就是挑好的工具（不是先说的一句「我来打开……」）。"""
    try:
        got = json.loads(text)
        return isinstance(got, dict) and bool(got.get("tool")) and isinstance(json.loads(got.get("args") or "{}"), dict)
    except (ValueError, TypeError):
        return False


_LIMIT = re.compile(r"usage limit|rate limit|limit reached|hit your .*limit|quota|\b429\b", re.I)
_BUSY = re.compile(r"capacity|overload|high demand|stream (?:disconnected|closed)|reconnect|timed? ?out"
                   r"|\b50[0234]\b|unavailable", re.I)
_LOGIN = re.compile(r"log ?in|\bauth|\b401\b|unauthorized", re.I)


def _failure(said: str, code: int) -> LLMError | LLMUnavailable:
    """没拿到回答：是没登录、额度用完，还是那边一时忙（等一会儿再问就行）。"""
    if _LIMIT.search(said):
        allowance.forget(CHATGPT)  # 刚用完：前一会儿查到的不算数
        left = min(allowance.windows(CHATGPT), key=lambda w: w["left"], default={})
        when = f"，{left['resets']} 恢复" if left.get("resets") else ""
        return LLMQuota(f"ChatGPT {codex_plan() or '订阅'}的额度用完了{when}", "到 ⚙ 设置 › 模型服务 换一家先用着。")
    if _BUSY.search(said):
        return LLMBusy(f"ChatGPT 这会儿忙不过来：{said[:200]}")
    if _LOGIN.search(said):
        return LLMError("ChatGPT 订阅没登录：去 设置 › 模型服务 登录", 401)
    return LLMError(f"ChatGPT 订阅没回答（{code}）：{said[:200] or '原因不明'}")


def installed_models() -> list[str]:
    """这个账号能用的模型：Codex 自己记下的那份清单里标着列出来的。读不到就只有「默认」。"""
    try:
        data = json.loads((Path.home() / ".codex" / "models_cache.json").read_text())
        names = [m.get("slug") or m.get("id") for m in data.get("models") or [] if m.get("visibility") == "list"]
        return [n for n in names if n] or [DEFAULT]
    except (OSError, ValueError, AttributeError):
        return [DEFAULT]


class CodexSubscription(ThreadStats):
    provider = "chatgpt_sub"
    base_url = ""
    api_key = None

    def __init__(self, model: str = "", timeout: float = 60) -> None:
        self.model = model or DEFAULT
        self.timeout = timeout
        self.tools_ok = True
        ThreadStats.__init__(self)

    def models(self) -> list[str]:
        return installed_models()

    def warm(self, messages: list[Message], tools: list[dict], wanted: object = None, eager: bool = False) -> bool:
        return False

    def chat(self, messages: list[Message], *, max_tokens: int | None = None, temperature: float | None = None,
             think: bool = False, max_seconds: float | None = None) -> str:
        return strip_think(self._ask(messages, None, think, max_seconds))

    def chat_tool(self, messages: list[Message], tools: list[dict], *, temperature: float | None = None,
                  think: bool = False, max_seconds: float | None = None,
                  deep: bool = False) -> tuple[str, dict] | None:
        text = self._ask(messages, tools, think, max_seconds)
        try:
            got = json.loads(text)
            args = json.loads(got.get("args") or "{}")
        except (ValueError, AttributeError):
            return None  # 没按格式答：调用方退回让模型写 JSON
        return (str(got.get("tool", "")), args if isinstance(args, dict) else {"_bad": got.get("args")})

    def _ask(self, messages: list[Message], tools: list[dict] | None, think: bool, max_seconds: float | None) -> str:
        cli = codex_cli()
        if cli is None:
            raise LLMUnavailable("先装 ChatGPT 的官方程序 Codex：在终端运行 brew install codex")
        system, parts = flatten(messages)
        if tools:
            system = f"{system}\n\n{_catalog(tools)}"
        with tempfile.TemporaryDirectory(prefix="cw-codex-") as tmp:
            work = Path(tmp)
            cfg: dict[str, object] = {f"features.{n}": False for n in OFF}
            cfg.update({"web_search": "disabled", "approval_policy": "never", "developer_instructions": system,
                        "model_reasoning_effort": "medium" if think else "low"})
            cmd = [cli, "exec", "--json", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                   "-s", "read-only", "-C", str(work)]
            for key, value in cfg.items():
                cmd += ["-c", f"{key}={_toml(value)}"]
            if self.model and self.model != DEFAULT:
                cmd += ["-m", self.model]
            texts: list[str] = []
            for i, p in enumerate(parts):
                if isinstance(p, bytes):
                    pic = work / f"pic{i}{'.png' if mime_of(p) == 'image/png' else '.jpg'}"
                    pic.write_bytes(p)
                    cmd.append(f"--image={pic}")
                    texts.append(f"（附图 {pic.name}）")
                else:
                    texts.append(p)
            if tools:
                schema = work / "pick.json"
                schema.write_text(json.dumps(_pick_schema(tools)))
                cmd += ["--output-schema", str(schema)]
            cmd.append("-")  # 正文从标准输入读：太长放不进命令行
            return self._run(cmd, "\n\n".join(texts), max_seconds or (MAX_THINK + 30 if think or tools else QUICK_LIMIT),
                             system, len(tools or []))

    def _run(self, cmd: list[str], stdin: str, limit: float, system: str, n_tools: int) -> str:
        answer: list[str] = []
        errors: list[str] = []
        began = time.monotonic()
        self.stats = {}
        stats: dict = {}  # on_line 在读输出的那条线程里跑，self.stats 是各线程各记各的：写在这里再交回来

        def on_line(line: str) -> bool:
            """返回 True = 要的已经拿到，不用等它收尾（它有时答完还接着再跑一轮，白用一份额度）。"""
            try:
                ev = json.loads(line)
            except ValueError:
                return False
            kind = ev.get("type", "")
            item = ev.get("item") or {}
            if kind == "item.completed" and item.get("type") == "agent_message":
                stats.setdefault("first", round(time.monotonic() - began, 2))
                answer.append(item.get("text", ""))
                return bool(n_tools) and _picked(answer[-1])
            elif kind == "turn.completed":
                u = ev.get("usage") or {}
                stats.update({"prompt": int(u.get("input_tokens") or 0), "cached": int(u.get("cached_input_tokens") or 0),
                              "out": int(u.get("output_tokens") or 0)})
            elif kind in ("error", "turn.failed"):
                errors.append(str(ev.get("message") or (ev.get("error") or {}).get("message") or ""))
            return False

        code = run_process(cmd, stdin, limit, on_line, linger=lambda: "out" in stats)
        stats["all"] = round(time.monotonic() - began, 2)
        self.stats = stats
        token_usage.record(self.provider, self.model, stats)
        text = (answer[-1] if answer else "").strip()
        if not text:
            raise _failure(" ".join(errors), code)
        if (sink := exchange_sink()) is not None:
            sink.append({"messages": [{"role": "system", "content": system[:2000]}], "tools": n_tools,
                         "reply": text, "calls": [], "stats": dict(self.stats)})
        return text
