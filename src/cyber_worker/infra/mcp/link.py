"""和一个 MCP 服务器的连接：自己一个线程跑 asyncio，连上后保持会话（列工具、按需调用），停下时关掉。

本机命令走 stdio（子进程），网址走 Streamable HTTP（以 /sse 结尾的或 type: sse 走老式 SSE）。
出错一律换成一句给人看的话，带怎么办（plain）。"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import json
import os
import shutil
import threading
from collections.abc import Callable
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from cyber_worker.engine.ports.mcp import McpUnavailable, ToolOutcome
from cyber_worker.infra.mcp import node
from cyber_worker.infra.mcp.config import standard

CONNECT_WAIT = 120     # 连接 + 列工具最多等多久（npx / uvx 第一次要下载，慢）
TEXT_MAX = 60_000      # 一次结果最多留多少字（再长的在对话里会折叠成「存为结果 #N」）
LOG_TAIL = 400         # 启动失败时从它自己的输出里取最后多少字说原因
EXTRA_PATH = ("/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local/bin"), str(Path.home() / ".cargo/bin"),
              str(Path.home() / ".volta/bin"), str(Path.home() / ".bun/bin"))  # 从图形界面启动时 PATH 很短
NEEDS = {"bunx": "Bun（bun.sh）", "uvx": "uv（docs.astral.sh/uv）", "uv": "uv（docs.astral.sh/uv）",
         "docker": "Docker Desktop（docker.com）"}
HTTP_WORDS = {401: "Unauthorized", 403: "Forbidden", 404: "Not Found"}
MIME_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


def search_path(extra: tuple[str, ...] = ()) -> str:
    parts = os.environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join([*extra, *parts, *(p for p in (*EXTRA_PATH,) if p not in parts)])


def missing_program(command: str, path: str | None = None) -> str:
    """命令在这台电脑上找不到：回一句要装什么；找得到回空。"""
    if (os.path.isabs(command) and os.path.exists(command)) or shutil.which(command, path=path or search_path()):
        return ""
    if Path(command).name in node.COMMANDS:  # Node.js 是自动下的：走到这里是没下成
        return "Node.js 还没下好，点「重试」再下一次"
    need = NEEDS.get(Path(command).name)
    return f"要先装 {need}，装好回来点「重试」" if need else f"找不到命令「{command}」：检查一下写对了没有"


def plain(e: BaseException, log: str = "") -> str:
    """异常 → 一句话。ExceptionGroup（anyio 的任务组）里挑最里面那个说。"""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    if isinstance(e, McpUnavailable):
        return str(e)
    status = getattr(getattr(e, "response", None), "status_code", None)
    said = str(getattr(getattr(e, "error", None), "message", "") or "")  # MCPError：HTTP 出错时 message 是状态的原文
    status = status or next((code for code, words in HTTP_WORDS.items() if said.startswith(words)), None)
    if status in (401, 403):
        return "密钥或令牌不对（或者没这个权限）：点进去删掉，重新加一次"
    if status == 404:
        return "这个地址上没有 MCP 服务：检查网址"
    if status:
        return f"服务器回了 {status}：过一会儿点「重试」"
    if isinstance(e, TimeoutError):
        return f"等了 {CONNECT_WAIT} 秒还没连上：点「重试」再试，还不行检查网络"
    name = type(e).__name__
    if "Connect" in name or isinstance(e, ConnectionError):
        return "连不上这个地址：检查网络和网址"
    if isinstance(e, FileNotFoundError):
        return f"找不到要运行的程序：{e.filename or e}"
    tail = log.strip()[-LOG_TAIL:].strip()
    if tail:
        return f"启动就出错了：{tail.splitlines()[-1][:200]}"
    return f"出错了：{str(e)[:200] or name}"


def outcome(res: Any) -> ToolOutcome:
    """CallToolResult → 文字 + 图片。"""
    texts: list[str] = []
    images: list[tuple[str, bytes]] = []
    for block in getattr(res, "content", None) or []:
        kind = getattr(block, "type", "")
        if kind == "text":
            texts.append(block.text)
        elif kind == "image":
            try:
                images.append((MIME_EXT.get(block.mime_type, ".png"), base64.b64decode(block.data)))
            except ValueError:
                texts.append("[一张读不出来的图]")
        elif kind == "resource":
            r = block.resource
            texts.append(getattr(r, "text", None) or f"[文件 {getattr(r, 'uri', '')}]")
        elif kind == "resource_link":
            texts.append(f"[链接 {getattr(block, 'name', '')}：{getattr(block, 'uri', '')}]")
        elif kind == "audio":
            texts.append("[一段声音]")
    structured = getattr(res, "structured_content", None)
    if not texts and structured is not None:
        texts.append(json.dumps(structured, ensure_ascii=False, indent=1))
    text = "\n".join(texts).strip()
    if len(text) > TEXT_MAX:
        text = text[:TEXT_MAX] + f"\n…（后面还有 {len(text) - TEXT_MAX} 字没带上）"
    return ToolOutcome(text, tuple(images), bool(getattr(res, "is_error", False)))


class ServerLink:
    """一个服务器的连接。state：connecting / ok / error / off。"""

    def __init__(self, key: str, spec: dict, log_dir: Path, on_change: Callable[[str], None],
                 node_root: Path | None = None) -> None:
        self.key, self.spec = key, spec
        self._node_root = node_root  # npx 要的 Node.js 电脑上没有时，自动下到这里
        self.title = str(spec.get("title") or key)
        self.state, self.error = "off", ""
        self.tools: list[Any] = []  # mcp_types.Tool
        self._log = log_dir / f"{key}.log"
        self._on_change = on_change
        self._loop: asyncio.AbstractEventLoop | None = None
        self._client: Any = None
        self._stop: asyncio.Event | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    def start(self) -> None:
        self.state, self.error, self.tools = "connecting", "", []
        self._ready.clear()
        self._thread = threading.Thread(target=self._main, name=f"mcp-{self.key}", daemon=True)
        self._thread.start()
        self._on_change(self.key)

    def wait(self, seconds: float) -> None:
        self._ready.wait(seconds)

    def stop(self) -> None:
        loop, stop = self._loop, self._stop
        if loop is not None and stop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(stop.set)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(5)
        self.state = "off"

    def _main(self) -> None:
        try:
            asyncio.run(self._run())
        except BaseException as e:  # noqa: BLE001 — 连接线程里什么错都要变成状态，不能让线程静静死掉
            self.state, self.error = "error", plain(e, self._read_log())
        finally:
            self._client = self._loop = None
            if self.state == "ok":  # 服务器自己断了（子进程退出、网络断）
                self.state, self.error = "error", "断开了：点「重试」再连"
            self._ready.set()
            self._on_change(self.key)

    def _read_log(self) -> str:
        try:
            return self._log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    async def _run(self) -> None:
        from mcp import Client

        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        async with AsyncExitStack() as stack:
            async with asyncio.timeout(CONNECT_WAIT):
                client = await stack.enter_async_context(Client(await self._transport(stack)))
                tools, cursor = [], None
                while True:
                    page = await client.list_tools(cursor=cursor)
                    tools += page.tools
                    cursor = page.next_cursor
                    if not cursor:
                        break
            self._client, self.tools, self.state, self.error = client, tools, "ok", ""
            self._ready.set()
            self._on_change(self.key)
            await self._stop.wait()
            self.state = "off"

    async def _transport(self, stack: AsyncExitStack) -> Any:
        from mcp.client.sse import sse_client
        from mcp.client.stdio import StdioServerParameters, stdio_client
        from mcp.client.streamable_http import streamable_http_client
        from mcp.shared._httpx_utils import create_mcp_http_client

        spec = standard(self.spec)
        if spec.get("url"):
            headers = {str(k): str(v) for k, v in (spec.get("headers") or {}).items()}
            if spec.get("type") == "sse":
                return sse_client(spec["url"], headers=headers)
            http = await stack.enter_async_context(create_mcp_http_client(headers=headers))
            return streamable_http_client(spec["url"], http_client=http)
        command = str(spec.get("command") or "")
        path = await asyncio.to_thread(self._path_for, command)
        if why := missing_program(command, path):
            raise McpUnavailable(why)
        self._log.parent.mkdir(parents=True, exist_ok=True)
        errlog = stack.enter_context(self._log.open("w", encoding="utf-8"))
        env = {"PATH": path, **{str(k): str(v) for k, v in (spec.get("env") or {}).items()}}
        return stdio_client(StdioServerParameters(
            command=shutil.which(command, path=path) or command,
            args=[str(a) for a in spec.get("args") or []], env=env, cwd=spec.get("cwd") or None), errlog=errlog)

    def _path_for(self, command: str) -> str:
        """启动命令用的 PATH：npx / node / npm 电脑上没有，就先自动下 Node.js 再加进去。"""
        if Path(command).name not in node.COMMANDS or self._node_root is None:
            return search_path()
        if got := node.installed(self._node_root):
            return search_path((str(got),))
        if shutil.which(command, path=search_path()):
            return search_path()
        try:
            return search_path((str(node.ensure(self._node_root)),))
        except (OSError, LookupError) as e:
            raise McpUnavailable(f"Node.js 没下载下来（{e}），检查一下网络再点「重试」") from e

    def call(self, tool: str, args: dict, timeout: float) -> ToolOutcome:
        loop, client = self._loop, self._client
        if self.state != "ok" or loop is None or client is None:
            raise McpUnavailable(f"{self.title} 现在没连上（{self.error or '正在连'}）：去设置 › MCP 里看一下")
        fut = asyncio.run_coroutine_threadsafe(client.call_tool(tool, args, read_timeout_seconds=timeout), loop)
        try:
            return outcome(fut.result(timeout + 10))
        except concurrent.futures.TimeoutError:
            fut.cancel()
            raise McpUnavailable(f"{self.title} 的「{tool}」{int(timeout)} 秒都没回") from None
        except Exception as e:  # 工具那边的任何错都说成一句话交给助手
            raise McpUnavailable(f"{self.title} 的「{tool}」出错了：{plain(e)}") from e
