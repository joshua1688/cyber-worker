"""工具注册表（tool registry）：工具名 → 执行函数。主循环按名字查表分派，不再一个个 if。

每组工具在自己的文件里用 @tool 登记；执行函数拿到 (runner, turn)，把结果写进 turn.done。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cyber_worker.automation.agent.context import TaskState, Turn  # noqa: F401  Turn 以前在这里


@dataclass(frozen=True)
class Tool:
    name: str
    run: Callable[[Any, Turn], None]
    window: bool  # 要有打开的程序才能用


TOOLS: dict[str, Tool] = {}


def tool(*names: str, window: bool = False):
    """登记一个执行函数，可以一次登记几个同类的工具名。"""
    def register(fn: Callable[[Any, Turn], None]):
        for name in names:
            if name in TOOLS:
                raise ValueError(f"工具 {name} 登记了两次")
            TOOLS[name] = Tool(name, fn, window)
        return fn
    return register


def get(name: str) -> Tool | None:
    return TOOLS.get(name)
