"""工具注册表（tool registry）：工具名 → 执行函数。主循环按名字查表分派，不再一个个 if。

每组工具在自己的文件里用 @tool 登记；执行函数拿到 (runner, turn)，把结果写进 turn.done。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Turn:
    """一次决定的执行上下文：工具要用的东西都在这里，不用传一长串参数。"""

    run: Any  # 这件事（Run）
    d: Any  # 模型这一步的决定（tool / args / think）
    driver: Any  # 操作的程序；还没打开时是 None
    screen: Any  # 虚拟屏范围
    done: list[str]  # 做过的事：结果写在这里，下一步交给模型
    held: dict  # 这件事开着的东西（虚拟屏、帧泵……）
    stop: Any  # 叫停的事件
    viewed: dict  # 看过的内容（读全部时记的）
    seen: dict  # 这一步画面上的控件：编号 → 字
    variables: dict  # 流程变量
    rec: Any  # 这件事边做边录的流程
    building: Any  # 正在新建的流程名；None = 没在新建
    steers: list[str] = field(default_factory=list)  # 用户中途补充的话
    typed_check: Any = None  # (一步) -> 要输入的内容可疑、先没做就 True（主循环的打字核对）
    acted: bool = False  # 这一步真看过 / 做过：画面上的不是上次留下的

    @property
    def args(self) -> dict:
        return self.d.args

    @property
    def recording(self):
        """新建流程时才录：没在新建就是 None。"""
        return self.rec if self.building else None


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
