"""要 JSON 回答：读不懂就重问一次，还不行算没结论；连不上照常抛出。"""

from __future__ import annotations

import pytest

from cyber_worker.engine.llm import FIX, ask_json, parse_json
from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable, Message


class FakeLLM:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls: list[list[Message]] = []

    def chat(self, messages, **kw):
        self.calls.append(list(messages))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.mark.parametrize("text, want", [
    ('{"reply": true}', {"reply": True}),
    ('好的：\n```json\n{"reply": false, "why": "闲聊"}\n```', {"reply": False, "why": "闲聊"}),
    ('结论是 {"reply": true} 。', {"reply": True}),
    ("[1, 2]", None),
    ("不回", None),
])
def test_parse_json(text, want):
    assert parse_json(text) == want


def test_ask_json_first_try():
    llm = FakeLLM('{"a": 1}')
    assert ask_json(llm, [Message("user", "q")]) == {"a": 1}
    assert len(llm.calls) == 1


def test_ask_json_retries_with_the_bad_answer():
    llm = FakeLLM("我觉得要回", '{"reply": true}')
    assert ask_json(llm, [Message("user", "q")]) == {"reply": True}
    second = llm.calls[1]
    assert second[-2] == Message("assistant", "我觉得要回") and second[-1] == Message("user", FIX)


def test_ask_json_gives_up_as_none():
    assert ask_json(FakeLLM("不知道", "还是不知道"), [Message("user", "q")]) is None
    assert ask_json(FakeLLM(LLMError("坏了"), LLMError("坏了")), [Message("user", "q")]) is None


def test_ask_json_unreachable_raises():
    with pytest.raises(LLMUnavailable):
        ask_json(FakeLLM(LLMUnavailable("连不上")), [Message("user", "q")])
