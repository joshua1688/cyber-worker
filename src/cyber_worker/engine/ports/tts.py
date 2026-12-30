"""语音合成接口（text-to-speech）：给一句话和音色，拿回一段 WAV。不关心用的是哪个模型。

实现：infra/speech/voice_service.py（Ming，本机单独一个进程跑）。
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Line:
    text: str
    preset: str       # 用哪个音色


class VoiceUnavailable(RuntimeError):
    """念不出来（组件没下载、这台电脑不支持、程序没起来）；原因是给人看的一句话。"""


class TextToSpeech(Protocol):
    def available(self) -> bool: ...

    def stream(self, line: Line, stop: threading.Event) -> Iterator[bytes]:
        """边合成边给：一小块一小块的 16 位单声道声音；stop 置位就停。"""
        ...

    def say(self, lines: list[Line], stop: threading.Event | None = None) -> bytes | None:
        """几段接成一个 WAV；等的时候又来了更新的一句，这句就不念了，返回 None。
        stop：对话里一句接一句，都要念，只有它置位了（被打断）才不念。"""
        ...
