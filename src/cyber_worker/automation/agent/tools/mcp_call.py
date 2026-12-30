"""mcp_call：调用设置 › MCP 里接上的外部服务的工具。结果当数据交给模型，回的图存进图片库给出编号。"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.media import captures
from cyber_worker.engine import planner
from cyber_worker.engine.ports.mcp import McpUnavailable, ToolServers

TIMEOUT = 120.0  # 一次调用最多等多久


class McpTools:
    """LiveRunner 的一部分：mcp 由工作室接上（infra/mcp/hub.McpHub）。"""
    mcp: ToolServers | None = None
    capture_dir: Path | None = None
    _begin: Callable[..., Any]

    def _mcp_call(self, run, d) -> str:
        server, name = str(d.args.get("server") or ""), str(d.args.get("tool") or "")
        if self.mcp is None:
            return "mcp_call 失败：这里没有接 MCP"
        info = next((t for t in self.mcp.tools() if t.server == server and t.name == name), None)
        self._begin(run, f"用{info.server_title}{info.title}" if info else f"用 {name}", d.think)
        try:
            got = self.mcp.call(server, name, dict(d.args.get("args") or {}), TIMEOUT)
        except McpUnavailable as e:
            return f"mcp_call 失败：{e}"
        saved = []
        for ext, data in got.images:
            try:
                saved.append(captures.save(Path(self.capture_dir or "user_data/captures"), data, ext, "mcp",
                                           where=info.server_title if info else server))
            except (OSError, ValueError):
                continue
        pics = f"\n（回了 {len(saved)} 张图：截图编号 {'、'.join(saved)}，要给用户看用 show）" if saved else ""
        if got.error:
            return f"mcp_call 失败：{name} 说出错了：\n{planner.as_data(got.text or '（没说原因）')}{pics}"
        return f"{name} 的结果：\n{planner.as_data(got.text or '（没有文字）')}{pics}"


@tool("mcp_call")
def _do_mcp_call(rt, c: Turn) -> None:
    c.done.append(rt._mcp_call(c.run, c.d))
