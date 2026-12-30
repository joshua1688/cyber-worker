"""ChatGPT 订阅：答到就收、出错分清是哪一种。"""
import sys

from cyber_worker.engine.ports.llm import LLMBusy, LLMError, LLMQuota
from cyber_worker.infra.llm import codex_sub
from cyber_worker.infra.llm.subscription import run_process


def test_only_a_real_pick_ends_the_ask():
    assert codex_sub._picked('{"tool": "open", "args": "{\\"target\\": \\"计算器\\"}"}')
    assert not codex_sub._picked("我来打开计算器。")
    assert not codex_sub._picked('{"tool": "open", "args": "{"}')


def test_process_stops_once_the_answer_is_in():
    code = "import time;print('a',flush=True);print('答',flush=True);time.sleep(20)"
    seen = []

    def on_line(line):
        seen.append(line.strip())
        return seen[-1] == "答"

    assert run_process([sys.executable, "-c", code], "", 10, on_line) == 0 and seen == ["a", "答"]


def test_failures_are_told_apart(monkeypatch):
    monkeypatch.setattr(codex_sub, "codex_plan", lambda: "免费版")
    monkeypatch.setattr(codex_sub.allowance, "windows",
                        lambda p: [{"name": "每月", "left": 0, "resets": "1 月 9 日 14:30"}])
    full = codex_sub._failure("You've hit your usage limit. Upgrade to Plus", 1)
    assert isinstance(full, LLMQuota) and "免费版" in str(full) and "1 月 9 日" in str(full) and full.wait is None
    assert isinstance(codex_sub._failure("Selected model is at capacity. Please try a different model.", 1), LLMBusy)
    assert isinstance(codex_sub._failure("stream disconnected before completion", 1), LLMBusy)
    assert codex_sub._failure("Please log in again", 1).status == 401
    assert type(codex_sub._failure("something odd", 1)) is LLMError
