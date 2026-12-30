"""API 和本地模型的词元用量：按天、按服务商累计；云端余额。"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, timedelta

import pytest

from cyber_worker.engine.ports.llm import LLMError, Message
from cyber_worker.infra.llm import token_usage
from cyber_worker.infra.llm.client import OpenAICompatLLM


@pytest.fixture
def file(tmp_path):
    token_usage.write_to(tmp_path / "state.db")
    yield tmp_path / "state.db"
    token_usage.write_to(None)


def test_tokens_add_up_by_provider(file):
    assert token_usage.totals(file) == {}
    token_usage.record("llamacpp", "a", {"prompt": 100, "cached": 900, "prompt_ms": 5, "out": 10})  # 读的不含缓存
    token_usage.record("llamacpp", "b", {"prompt": 50, "out": 5, "prompt_ms": 5})
    token_usage.record("deepseek", "c", {"prompt": 1000, "cached": 900, "out": 20})  # 读的含缓存
    token_usage.record("deepseek", "c", {"error": "LLMCancelled"})  # 没报数的不估
    token_usage.record("claude_sub", "d", {"prompt": 7, "out": 7})
    got = token_usage.totals(file)
    assert got["llamacpp"]["today"] == {"asks": 2, "input": 1050, "cached": 900, "output": 15} == got["llamacpp"]["month"]
    assert got["deepseek"]["today"] == {"asks": 1, "input": 1000, "cached": 900, "output": 20}
    assert got["claude_sub"]["days"] == [0] * 29 + [14]


def test_older_days_count_for_the_chart_not_for_today(file):
    token_usage.record("kimi", "m", {"prompt": 5, "out": 1})
    now = date.today()
    with closing(sqlite3.connect(file)) as db, db:
        db.executemany("INSERT INTO llm_usage VALUES (?, 'kimi', 'm', 1, ?, 0, 0)",
                       [((now - timedelta(days=29)).isoformat(), 40), ((now - timedelta(days=70)).isoformat(), 900)])
    got = token_usage.totals(file)["kimi"]
    assert got["today"]["input"] == 5 and got["days"] == [40] + [0] * 28 + [6]


def test_a_service_that_refuses_the_usage_option_is_asked_again_without_it(file, monkeypatch):
    seen = []

    def send(self, body, calls=None, limit=None):
        seen.append(self.usage_ok)
        if self.usage_ok:
            raise LLMError("模型服务报错（400）：unknown field stream_options", 400)
        self.stats = {"prompt": 3, "out": 1}
        return "好"
    monkeypatch.setattr(OpenAICompatLLM, "_send", send)
    llm = OpenAICompatLLM("http://127.0.0.1:1/usage", "m")
    assert llm.chat([Message("user", "问")]) == "好" and llm.chat([Message("user", "问")]) == "好"
    assert seen == [True, False, False] and token_usage.totals(file)["custom"]["today"]["asks"] == 2


def test_balances_read_both_official_formats():
    line = {"currency": "CNY", "total_balance": "194.06"}
    assert token_usage.read_balance({"balance_infos": [line]}) == "¥194.06"
    assert token_usage.read_balance({"balance_infos": [line, {"currency": "USD", "total_balance": "0"}]}) == "¥194.06"
    assert token_usage.read_balance({"data": {"available_balance": 49.58894}}) == "¥49.59"
    assert token_usage.balance("openai", "k") == token_usage.balance("deepseek", None) == ""


def test_big_numbers_are_short():
    assert [token_usage.short(n) for n in (999, 12345, 30000, 320_000_000)] == ["999", "1.2 万", "3 万", "3.2 亿"]
