"""模型接口：决策层只知道「发几句话，拿回一段字」，不知道是本地模型还是云端、走什么协议。

实现：infra/llm/client.py（兼容 OpenAI 的 /v1/chat/completions：Ollama、LM Studio、vLLM、云端厂商都能用）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str
    images: tuple[bytes, ...] = ()  # 跟这句话一起给模型看的图片（JPEG / PNG 字节）；模型要能看图


class LLMTooLong(Exception):
    """连得上，也一直在写，就是想得太久还没写完。partial：已经写出来的最后一段（查它在哪打转）。"""

    def __init__(self, message: str = "", partial: str = "") -> None:
        super().__init__(message)
        self.partial = partial


class LLMUnavailable(RuntimeError):
    """连不上（地址不对、本地服务器没开、超时）：稍后再试，别当成模型说了什么。"""


class LLMError(RuntimeError):
    """连上了但出错（模型名不对、服务报错、回的东西读不懂）。status：服务回的 HTTP 状态码（401 = 密钥不对）。"""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class LLM(Protocol):
    def chat(self, messages: list[Message], *, max_tokens: int | None = None,
             temperature: float | None = None, max_seconds: float | None = None) -> str:
        """返回模型的正式回答（思考过程已去掉）。连不上抛 LLMUnavailable，其余错误抛 LLMError。"""
        ...
