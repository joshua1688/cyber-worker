"""PlatformPort：决策层眼里的一个平台（应用）能做哪些事。

一个应用能做的事就是它的工作流：「刷视频」「群里发消息」「评论朋友圈」……不分种类，叫法随平台。
决策层（以后是模型）看每个操作的名字、说明和要填的变量（带说明），决定做哪个、填什么；
不知道工作流里的坐标、窗口、步骤。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Operation:
    name: str  # 操作名 = 工作流名（「群里发消息」）
    description: str  # 一句话说它做什么
    inputs: dict[str, str]  # 要填的变量 → 说明（该填什么），没写说明的是空字符串
    sends: bool  # 会把东西发出去（有「发送」步骤）：以后接模型时要先等你确认


@dataclass(frozen=True)
class ActionResult:
    ok: bool  # 做成了（空跑走到「发送」前停下也算）
    status: str  # ok / dry_run_stopped / aborted / failed / cancelled / unknown（没有这个操作）
    reason: str = ""  # 没做成时的原因，一句人话，带怎么修
    run_id: str | None = None  # 审计里这次运行的编号


class PlatformPort(Protocol):
    name: str  # 平台目录名（qq、wechat）

    def operations(self) -> list[Operation]:
        """这个应用能做的事（它的工作流）。"""

    def do(self, operation: str, inputs: dict[str, str] | None = None, *, dry_run: bool = False) -> ActionResult:
        """做一件事：operation 是操作名，inputs 是变量的值。"""
