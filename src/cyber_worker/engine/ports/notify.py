"""通知渠道端口（notification channel）：把事件推到聊天软件，双向渠道还能收用户回复（inbound message）。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

# 事件类型（event kind）
ASK, REVIEW, DONE, FAILED, LIVE, RECORDING = "ask", "review", "done", "failed", "live", "recording"
KINDS = (ASK, REVIEW, DONE, FAILED, LIVE, RECORDING)


@dataclass(frozen=True)
class Notice:
    kind: str
    title: str
    text: str = ""
    link: str = ""
    image: str = ""  # 本地图片路径（录像缩略图）；渠道不支持图片时忽略


@dataclass(frozen=True)
class Inbound:
    """用户在聊天软件里发来的一句话。target：回复要发到哪（会话 / 用户 id），由渠道自己解释。"""
    text: str
    target: str = ""


class NotifyError(Exception):
    """推送失败；消息是给用户看的一句话（怎么修）。"""


class Channel(Protocol):
    two_way: bool

    def send(self, notice: Notice) -> None: ...  # 失败抛 NotifyError

    def start(self, on_message: Callable[[Inbound], None]) -> None: ...  # 双向渠道开始收消息；仅推送的渠道什么都不做

    def stop(self) -> None: ...

    @property
    def state(self) -> tuple[str, str]: ...  # (connected | binding | error | off, 说明)
