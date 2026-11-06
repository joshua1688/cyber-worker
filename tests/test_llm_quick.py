"""先请模型别写思考过程；服务不认这个字段就不再带。"""

from __future__ import annotations

import pytest

from cyber_worker.engine.ports.llm import LLMError, Message
from cyber_worker.infra.llm.client import OpenAICompatLLM

ANSWER = {"choices": [{"message": {"content": "好"}}]}


def _client(behave):
    llm = OpenAICompatLLM("http://x/v1", "m")
    sent = []

    def stream(body, limit=None):
        sent.append(body)
        return behave(body)["choices"][0]["message"]["content"]

    llm._stream = stream
    return llm, sent


def test_thinking_is_turned_off():
    llm, sent = _client(lambda body: ANSWER)
    assert llm.chat([Message("user", "问")]) == "好"
    assert sent[0]["chat_template_kwargs"] == {"enable_thinking": False}


def test_a_server_that_refuses_the_field_still_works_and_is_not_asked_again():
    def behave(body):
        if "chat_template_kwargs" in body:
            raise LLMError("不认识的字段", 400)
        return ANSWER

    llm, sent = _client(behave)
    assert llm.chat([Message("user", "问")]) == "好"
    assert llm.chat([Message("user", "问")]) == "好"
    assert len(sent) == 3 and "chat_template_kwargs" not in sent[2]


def test_other_errors_are_not_swallowed():
    def behave(body):
        raise LLMError("密钥不对", 401)

    llm, _ = _client(behave)
    with pytest.raises(LLMError):
        llm.chat([Message("user", "问")])


def test_hard_decisions_may_think():
    llm, sent = _client(lambda body: ANSWER)
    llm.chat([Message("user", "问")], think=True)
    assert "chat_template_kwargs" not in sent[0]

