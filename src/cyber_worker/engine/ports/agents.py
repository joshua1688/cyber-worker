"""操控别的智能体的接口：把一件活派给它，看它一步步做、替用户答它的请示、拿回改了哪些文件。

具体实现在 infra/agents（ACP，Agent Client Protocol）；规划器只看到能派活的有哪几个。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class AgentInfo:
    """一个能派活的智能体。"""

    key: str
    title: str
    icon: str = ""
    default: bool = False


@dataclass
class ToolStep:
    """它做的一步（ACP 的 tool call）。state：run / done / failed。"""

    id: str
    kind: str = "other"  # read / edit / delete / move / search / execute / think / fetch / switch_mode / other
    title: str = ""
    note: str = ""       # 它自己写的一句说明
    command: str = ""
    paths: tuple[str, ...] = ()
    emptied: tuple[str, ...] = ()  # 这一步会整个清空或删掉的文件
    state: str = "run"
    refused: bool = False  # 问了用户，用户不让做
    edits: dict[str, FileChange] = field(default_factory=dict)  # 这一步要改的行，按文件


@dataclass(frozen=True)
class AskOption:
    id: str
    name: str
    kind: str  # allow_once / allow_always / reject_once / reject_always


@dataclass(frozen=True)
class PermissionAsk:
    """它动手前的请示。"""

    step: ToolStep
    options: tuple[AskOption, ...]


@dataclass
class FileChange:
    """一个文件的改动。status：new / edited / removed。
    lines 是给用户看的：(+ / - / 空格是原文 / @ 是中间隔了一段, 内容, 行号)。"""

    path: str
    status: str
    added: int = 0
    removed: int = 0
    lines: list[tuple[str, str, int]] = field(default_factory=list)
    note: str = ""
    generated: bool = False  # 跑测试之类顺带生成的新文件（项目的 .gitignore 里写着不算改动的）


class AgentTurn(Protocol):
    """派出去的一件活。version 每变一次加一。"""

    version: int
    log_id: str  # 直播窗里的「终端」按它取过程
    steps: list[ToolStep]
    plan: list[tuple[str, str]]  # 它自己列的计划：(要做的事, pending / in_progress / completed)
    text: str
    error: str
    stopped: bool
    asking: PermissionAsk | None

    def done(self) -> bool: ...

    def answer(self, option: str | None) -> None:
        """答请示：选项编号；None = 不答了（取消这一步）。"""
        ...

    def redirect(self, words: str) -> None:
        """正在请示的这一步不做，停下手上的，把用户的话交给它接着干（还是这一件活）。"""
        ...

    def cancel(self) -> None: ...

    def changes(self) -> tuple[str, list[FileChange]]:
        """做完以后：（改动编号，改了哪些文件）。"""
        ...


class AgentHost(Protocol):
    def ready(self) -> list[AgentInfo]: ...

    def policy(self, key: str) -> str:
        """改文件、运行命令前问不问用户：none / commands / all。"""
        ...

    def recent(self) -> list[str]: ...

    def reopen_id(self, key: str) -> str:
        """这次会话能用原版程序在终端里接着：会话编号；不能是空的。"""
        ...

    def last_folder(self, key: str) -> Path | None:
        """最近和它聊的那次在哪个文件夹，还接得上；接不上回 None。"""
        ...

    def start(self, key: str, folder: Path, task: str, fresh: bool = False, images: Sequence[bytes] = ()) -> AgentTurn: ...

    def current(self, key: str) -> AgentTurn | None: ...


class AgentUnavailable(RuntimeError):
    """没装、没登录、启动不了：message 是一句给人看的话，带怎么办。"""
