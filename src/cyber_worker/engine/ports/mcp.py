"""MCP（Model Context Protocol）客户端的接口：接上的服务器各有一批工具，助手按名字调用。

具体实现在 infra/mcp（官方 Python SDK）；规划器只看到工具清单，调用经 automation/agent/tools/mcp 走这个接口。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ToolInfo:
    """一个能调用的工具。read_only：服务器声明它只读（readOnlyHint）；没声明当作会改东西（fail-safe）。"""

    server: str          # 服务器编号（mcp.json 里的 key）
    server_title: str    # 给人看的服务器名（高德地图）
    name: str            # 工具名（原样调用）
    title: str           # 给人看的一句名字（有中文说明就用中文）
    description: str     # 做什么
    schema: dict = field(default_factory=dict)  # 参数的 JSON Schema（inputSchema）
    read_only: bool = False


@dataclass(frozen=True)
class ToolOutcome:
    """调用结果：文字（文本块、结构化结果）+ 图片（扩展名, 字节）；error = 工具自己说失败了（isError）。"""

    text: str
    images: tuple[tuple[str, bytes], ...] = ()
    error: bool = False


class McpUnavailable(RuntimeError):
    """服务器没连上、断了、或这个工具没开：message 是一句给人看的话，带怎么办。"""


class ToolServers(Protocol):
    def tools(self) -> list[ToolInfo]:
        """现在能用的工具：服务器开着、连上了、这个工具没被关掉。"""
        ...

    def call(self, server: str, tool: str, args: dict, timeout: float = 120.0) -> ToolOutcome:
        """调用一个工具；服务器不在、没连上 → McpUnavailable。"""
        ...
