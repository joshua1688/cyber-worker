"""订阅当模型：对话怎么摊平、统一工厂建哪一家、ChatGPT 的工具回答怎么读、子进程怎么拿到同一家。"""

from __future__ import annotations

import json

from cyber_worker.engine.ports.llm import Message
from cyber_worker.infra.llm import build
from cyber_worker.infra.llm.claude_sub import ClaudeSubscription
from cyber_worker.infra.llm.client import OpenAICompatLLM
from cyber_worker.infra.llm.codex_sub import CodexSubscription
from cyber_worker.infra.llm.subscription import complete_openai, flatten, openai_messages


def test_single_question_stays_plain():
    system, parts = flatten([Message("system", "规矩"), Message("user", "你好", (b"\x89PNGx",))])
    assert system == "规矩" and parts == ["你好", b"\x89PNGx"]


def test_conversation_is_tagged_in_order():
    _, parts = flatten([Message("system", "s"), Message("user", "做事"),
                        Message("assistant", "", tool_call=("look", {"a": 1})), Message("tool", "画面")])
    assert parts == ["<user>\n做事\n</user>", '<tool_call name="look">{"a": 1}</tool_call>',
                     "<tool_result>\n画面\n</tool_result>"]


def test_factory_builds_the_chosen_one(monkeypatch):
    assert isinstance(build.make("claude_sub", "", ""), ClaudeSubscription)
    assert isinstance(build.make("chatgpt_sub", "", "gpt-x"), CodexSubscription)
    assert isinstance(build.make("ollama", "http://h/v1", "m"), OpenAICompatLLM)
    env = build.env_of(build.make("claude_sub", "", "claude-sonnet-5-5"), "claude_sub")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    child = build.from_env()
    assert isinstance(child, ClaudeSubscription) and child.model == "claude-sonnet-5-5"


def test_codex_tool_answer_is_read(monkeypatch):
    llm = CodexSubscription("gpt-x")
    monkeypatch.setattr(llm, "_ask", lambda *a: json.dumps({"tool": "click", "args": json.dumps({"ref": "e3"})}))
    assert llm.chat_tool([Message("user", "点")], []) == ("click", {"ref": "e3"})
    monkeypatch.setattr(llm, "_ask", lambda *a: "不是 JSON")
    assert llm.chat_tool([Message("user", "点")], []) is None


def test_openai_body_round_trip():
    class Echo:
        def chat(self, messages, **kw):
            return f"{len(messages)}:{messages[0].content}:{len(messages[0].images)}"
    body = {"messages": [{"role": "user", "content": [
        {"type": "text", "text": "看图"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBO"}}]}]}
    assert [m.content for m in openai_messages(body)] == ["看图"]
    assert complete_openai(Echo(), body)["choices"][0]["message"]["content"] == "1:看图:1"
