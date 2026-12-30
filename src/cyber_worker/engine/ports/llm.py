"""模型接口：决策层只知道「发几句话，拿回一段字」，不知道是本地模型还是云端、走什么协议。

实现：infra/llm/client.py（兼容 OpenAI 的 /v1/chat/completions：Ollama、LM Studio、vLLM、云端厂商都能用）。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    images: tuple[bytes, ...] = ()  # 跟这句话一起给模型看的图片（JPEG / PNG 字节）；模型要能看图
    tool_call: tuple[str, dict] | None = None  # assistant：这一次调了哪个工具、带什么参数（工具名, 参数）
    call_id: str = ""  # assistant 的工具调用和回它的 tool 消息用同一个编号


class LLMTooLong(Exception):
    """连得上，也一直在写，就是想得太久还没写完。partial：已经写出来的最后一段（查它在哪打转）。
    thought：想到一半的最后一段，再问时接着用。looped：停下是因为在复读；written：复读之前已经写好的那部分回答。"""

    def __init__(self, message: str = "", partial: str = "", thought: str = "", looped: bool = False,
                 written: str = "") -> None:
        super().__init__(message)
        self.partial, self.thought, self.looped, self.written = partial, thought, looped, written


class LLMUnavailable(RuntimeError):
    """连不上（地址不对、本地服务器没开、超时）：稍后再试，别当成模型说了什么。"""


class LLMBusy(LLMUnavailable):
    """连得上，但服务暂时答不了（正在加载模型、卡住不动）：等一会儿再试，不用查网络。"""


class LLMError(RuntimeError):
    """连上了但出错（模型名不对、服务报错、回的东西读不懂）。status：服务回的 HTTP 状态码（401 = 密钥不对）。"""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class LLMOverflow(LLMError):
    """上下文装不下：同时算的几个加起来（或这一个自己）超过了服务的上下文长度。"""


class LLMQuota(LLMError):
    """服务说额度不够（429 / 402）。话是给用户看的：hint = 怎么办；wait = 等这么多秒再问就行（None = 等也没用）。"""

    def __init__(self, message: str, hint: str = "", wait: float | None = None, status: int | None = 429) -> None:
        super().__init__(message, status)
        self.hint = hint
        self.wait = wait


class LLMCancelled(LLMError):
    """叫停了（停下按钮）：正在等的回答不要了，连接已经断开。"""


_abort = threading.local()


@contextmanager
def cancel_on(event: threading.Event) -> Iterator[None]:
    """这条线程上的模型请求，event 一置位就中断（抛 LLMCancelled）：停下时不用等模型把这一步想完（规划常要二三十秒）。"""
    before = getattr(_abort, "event", None)
    _abort.event = event
    try:
        yield
    finally:
        _abort.event = before


def cancel_event() -> threading.Event | None:
    """这条线程挂着的停止信号（没有就是 None）。"""
    return getattr(_abort, "event", None)


_meter = threading.local()


@contextmanager
def meter_on(report) -> Iterator[None]:
    """这条线程上的模型请求报速度（录像、直播左上角的卡片用）：report(state, tps)，tps 是每秒词元数，
    state = read（在读提示，tps 是读的速度：边读边报，或者上一次实测的，不知道是 None）/ out（在出字，边出边报出字速度）/
    pre（读完了，这次读提示的实测速度）/ idle（这次问完，tps 是这次出字的平均）。"""
    before = getattr(_meter, "report", None)
    _meter.report = report
    try:
        yield
    finally:
        _meter.report = before


_reader = threading.local()


@contextmanager
def stream_to(on_text: Callable[[str], None]) -> Iterator[None]:
    """这条线程上的模型请求，写出一段就交一段（语音对话边写边念）。不会边写边给的服务一段也不交，照旧等整段。"""
    before = getattr(_reader, "on_text", None)
    _reader.on_text = on_text
    try:
        yield
    finally:
        _reader.on_text = before


def text_reader() -> Callable[[str], None] | None:
    """这条线程上等着收字的（没有就是 None）。"""
    return getattr(_reader, "on_text", None)


_kept = threading.local()


@contextmanager
def keep_prompt() -> Iterator[None]:
    """这条线程上的模型请求，开头每次都一样、马上还会再问（语音对话）：让服务留着读过的开头，下一句早点出第一个字。"""
    before = getattr(_kept, "on", False)
    _kept.on = True
    try:
        yield
    finally:
        _kept.on = before


def keeps_prompt() -> bool:
    return getattr(_kept, "on", False)


_record = threading.local()


@contextmanager
def record_on(sink: list) -> Iterator[None]:
    """这条线程上的模型请求，每次问完把发出去的消息和模型回的原文记进 sink（调试模式录像旁的完整提示词用）。"""
    before = getattr(_record, "sink", None)
    _record.sink = sink
    try:
        yield
    finally:
        _record.sink = before


def exchange_sink() -> list | None:
    """这条线程挂着的提示词记录（没有就是 None）。"""
    return getattr(_record, "sink", None)


_owner = threading.local()


@contextmanager
def asking_for(owner: str) -> Iterator[None]:
    """这条线程上的模型请求是替哪件事问的：几件事一起问、服务装不下时，按事轮流（infra/llm/gate）。"""
    before = getattr(_owner, "name", "")
    _owner.name = owner
    try:
        yield
    finally:
        _owner.name = before


def request_owner() -> str:
    """这条线程的请求替哪件事问的；没说是空。"""
    return getattr(_owner, "name", "")


def token_meter():
    """这条线程挂着的速度回报（没有就是 None）。"""
    return getattr(_meter, "report", None)


class LLM(Protocol):
    def chat(self, messages: list[Message], *, max_tokens: int | None = None,
             temperature: float | None = None, think: bool = False, max_seconds: float | None = None) -> str:
        """返回模型的正式回答（思考过程已去掉）。think：让模型先想再答（会慢）。
        连不上抛 LLMUnavailable，其余错误抛 LLMError。"""
        ...
