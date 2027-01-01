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


def test_a_failed_clean_up_keeps_the_answer_but_a_cancel_still_stops():
    import pytest

    from cyber_worker.engine.llm import best_effort
    from cyber_worker.engine.ports.llm import LLMCancelled, LLMError, LLMTooLong, LLMUnavailable

    def fails(e):
        def improve(_):
            raise e
        return improve
    for e in (LLMTooLong("慢"), LLMUnavailable("断"), LLMError("错")):
        assert best_effort(fails(e), "写好的回答") == "写好的回答"
    assert best_effort(str.strip, " 好 ") == "好"
    with pytest.raises(LLMCancelled):
        best_effort(fails(LLMCancelled("停")), "写好的回答")


def test_an_answer_cut_at_the_length_limit_keeps_its_finished_items():
    from cyber_worker.engine.llm import parse_cut
    cut = '{"missing": [{"ask": "三个{人}", "why": "只有\\"两\\"个"}, {"ask": "电'
    assert parse_cut(cut) == {"missing": [{"ask": "三个{人}", "why": '只有"两"个'}]}
    assert parse_cut('{"conflicts": [{"a": "1 月') is None and parse_cut("没有问题") is None
