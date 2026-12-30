"""订阅的剩余用量：两家官方程序的回答换成同一种格式。"""
from __future__ import annotations

import json
import time
from datetime import datetime

import pytest

from cyber_worker.infra.llm import allowance, subscription


@pytest.fixture
def program(monkeypatch):
    """假的官方程序：把 answer 一行行回给调用方，数一共问了几次。"""
    box = {"answer": [], "asked": 0}

    def run(cmd, stdin, limit, on_line, **kw):
        box["asked"] += 1
        any(on_line(json.dumps(m)) for m in box["answer"])
        return 0
    monkeypatch.setattr(subscription, "run_process", run)
    monkeypatch.setattr(subscription, "claude_cli", lambda: "claude")
    monkeypatch.setattr(subscription, "codex_cli", lambda: "codex")
    monkeypatch.setattr(allowance, "_kept", {})
    return box


def test_claude_reports_each_window(program):
    program["answer"] = [
        {"type": "control_response", "response": {"request_id": "0", "response": {}}},
        {"type": "control_response", "response": {"request_id": "1", "response": {"rate_limits": {
            "five_hour": {"utilization": 5, "resets_at": "2020-01-02T03:00:00+00:00"},
            "seven_day": {"utilization": 33.6, "resets_at": None}, "seven_day_opus": None}}}}]
    five, week = allowance.windows(subscription.CLAUDE)
    assert (five["name"], five["left"], week["name"], week["left"], week["resets"]) == ("5 小时", 95, "每周", 66, "")
    assert "月" in five["resets"]


def test_chatgpt_reports_its_windows_and_is_asked_once(program):
    now = time.time()
    program["answer"] = [{"id": 1, "result": {}}, {"id": 2, "result": {"rateLimits": {
        "primary": {"usedPercent": 77, "windowDurationMins": 43800, "resetsAt": now}, "secondary": None}}}]
    want = [{"name": "每月", "left": 23, "resets": f"{datetime.fromtimestamp(now):%H:%M}"}]  # 今天恢复的只写几点
    assert allowance.windows(subscription.CHATGPT) == want == allowance.windows(subscription.CHATGPT)
    assert program["asked"] == 1
    allowance.forget(subscription.CHATGPT)  # 换了账号：重新问
    allowance.windows(subscription.CHATGPT)
    assert program["asked"] == 2


def test_nothing_is_made_up_when_it_cannot_be_read(program, monkeypatch):
    out, odd = {"error": {"message": "not logged in"}}, {"result": {"rateLimits": {"primary": {}}}}
    for answer in ([], [{"id": 2, **out}], [{"id": 2, **odd}]):
        program["answer"] = answer
        assert allowance.windows(subscription.CHATGPT) == []
    monkeypatch.setattr(subscription, "codex_cli", lambda: None)
    assert allowance.windows(subscription.CHATGPT) == []
