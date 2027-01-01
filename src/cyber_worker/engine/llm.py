"""调用模型的公共做法（不管哪家模型）：要一个 JSON 回答，格式不对重问一次，还不对就算没回答。

判断「要不要回」用它：解析失败一律当作没有结论，绝不因为读不懂就去发东西。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from typing import TypeVar

from cyber_worker.engine.ports.llm import LLM, LLMCancelled, LLMError, LLMTooLong, LLMUnavailable, Message

log = logging.getLogger(__name__)
T = TypeVar("T")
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


def parse_cut(text: str) -> dict | None:
    """写到长度上限断掉的 JSON 对象：退到最后一条写完整的，补上括号。一条完整的都没有返回 None。"""
    start, ends = text.find("{"), [i for i, ch in enumerate(text) if ch == "}"]
    for end in reversed(ends):
        kept, opened, quoted, escaped = text[start:end + 1], [], False, False
        for ch in kept:
            if escaped:
                escaped = False
            elif quoted:
                escaped, quoted = ch == "\\", ch != '"'
            elif ch == '"':
                quoted = True
            elif ch in "{[":
                opened.append("}" if ch == "{" else "]")
            elif ch in "}]" and opened:
                opened.pop()
        try:
            value = json.loads(kept + "".join(reversed(opened)))
        except ValueError:
            continue
        return value if isinstance(value, dict) else None
    return None


def best_effort(improve: Callable[[T], T], value: T) -> T:
    """可有可无的后处理（润色、换词）：模型超时、连不上、出错就用原来的 value，不连累已经写好的内容。用户叫停照常抛出。"""
    try:
        return improve(value)
    except LLMCancelled:
        raise
    except (LLMTooLong, LLMUnavailable, LLMError) as e:
        log.warning("post-processing skipped: %s", e)
        return value


def ask_json(llm: LLM, messages: list[Message], *, retries: int = RETRIES, tell_errors: bool = False,
             **kw) -> dict | None:
    """问一个要 JSON 回答的问题。读不懂就带上原回答重问；最后还不行返回 None。
    连不上（LLMUnavailable）照常抛出：调用方要稍后重试，而不是当成「没有结论」。
    限了长度（max_tokens）写到一半断掉的，留下前面写完整的几条。
    tell_errors：服务报错（密钥不对、没有这个模型）也抛出来，让调用方跟用户说清原因；默认当成没有结论。"""
    history = list(messages)
    for attempt in range(retries + 1):
        try:
            text = llm.chat(history, **kw)
        except LLMError as e:
            log.warning("问模型出错（第 %d 次）：%s", attempt + 1, e)
            if attempt == retries:
                if tell_errors:
                    raise
                return None
            continue
        value = parse_json(text)
        if value is None and kw.get("max_tokens"):
            value = parse_cut(text)
        if value is not None:
            return value
        history = [*history, Message("assistant", text), Message("user", FIX)]
    return None


def call_args(got: dict) -> dict:
    """模型写成字的工具调用 {"tool": …, "args": {…}} 里的参数。位置写偏了也认：args 写成 JSON 字符串、
    直接写成一串步骤，或者参数和 tool 并排写在外层。"""
    args = got.get("args")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = None
    if isinstance(args, list):
        args = {"list": args}
    out = dict(args) if isinstance(args, dict) else {}
    for k, v in got.items():
        if k not in ("tool", "args"):
            out.setdefault(k, v)
    return out
