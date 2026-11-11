"""调用大模型的公共做法（不管哪家模型）：要一个 JSON 回答，格式不对重问一次，还不对就算没回答。

判断「要不要回」用它：解析失败一律当作没有结论，绝不因为读不懂就去发东西。
"""

from __future__ import annotations

import json
import re

from cyber_worker.engine.ports.llm import LLM, LLMError, Message

RETRIES = 1  # 格式不对再问几次
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)

FIX = "上面的回答不是要求的 JSON。只回一个 JSON 对象，不要别的字。"


def parse_json(text: str) -> dict | None:
    """从回答里取出一个 JSON 对象：整段、```json 代码块里、第一个 { 到最后一个 }，或者开头那一个完整的对象。"""
    candidates = [text.strip()]
    candidates += [m.strip() for m in _FENCE.findall(text)]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for c in candidates:
        try:
            value = json.loads(c)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    if start >= 0:  # 第一个对象后面还跟着别的（模型复读、多写了「}」）：只取第一个完整的
        try:
            value, _ = json.JSONDecoder().raw_decode(text[start:])
        except ValueError:
            return None
        if isinstance(value, dict):
            return value
    return None


def ask_json(llm: LLM, messages: list[Message], *, retries: int = RETRIES, **kw) -> dict | None:
    """问一个要 JSON 回答的问题。读不懂就带上原回答重问；最后还不行返回 None。
    连不上（LLMUnavailable）照常抛出：调用方要稍后重试，而不是当成「没有结论」。"""
    history = list(messages)
    for attempt in range(retries + 1):
        try:
            text = llm.chat(history, **kw)
        except LLMError:
            if attempt == retries:
                return None
            continue
        value = parse_json(text)
        if value is not None:
            return value
        history = [*history, Message("assistant", text), Message("user", FIX)]
    return None
