"""实时语音对话接口（full-duplex voice conversation）：声音一直送进来，它自己决定什么时候听、什么时候说。

实现：automation/talk/session.py（识别 → 大模型 → 合成接力）。换成听说一体的模型时照这个接口再写一个，页面和干活那边不用动。
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

# 交给页面的：一条事件（dict），或者第几轮的一块声音（轮次, 16 位单声道）
Emit = Callable[[dict | tuple[int, bytes]], None]


class Conversation(Protocol):
    def feed(self, pcm: bytes) -> None:
        """麦克风的声音：16 kHz、16 位、单声道，一直送，安静时也送。"""
        ...

    def played(self, turn: int, seconds: float) -> None:
        """第几轮的声音，页面放到第几秒了。"""
        ...

    def notice(self, text: str) -> None:
        """干活那边有消息（做完了、要问一句）：等没人说话的空档再说。"""
        ...

    def close(self) -> None: ...
