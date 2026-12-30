"""提前到了等到几点：到点马上回来，用户说话先回来，太久的改用定时任务。"""
from __future__ import annotations

import datetime
import queue
import time

import pytest

from cyber_worker.automation.agent.tools.screen import ScreenTools
from cyber_worker.engine.planner import Situation, check
from cyber_worker.engine.planner.situation import Rejected


class Runner(ScreenTools):
    def __init__(self):
        self._inbox, self._sleep, self._check = queue.Queue(), time.sleep, lambda: None


def at(seconds: float) -> str:
    return (datetime.datetime.now() + datetime.timedelta(seconds=seconds)).strftime("%H:%M:%S")


def test_returns_right_at_the_time():
    until = at(2)
    assert Runner()._wait_until(until) == f"等到了 {until}"
    assert datetime.datetime.now().strftime("%H:%M:%S") == until


def test_comes_back_when_the_user_speaks_or_it_is_past_or_too_far():
    r = Runner()
    assert "已经过了" in r._wait_until("00:00")
    r._inbox.put("先别领")
    assert "用户说话了" in r._wait_until(at(20))
    if datetime.datetime.now().hour < 22:
        assert "schedule.add" in r._wait_until(at(3600))


def test_the_time_is_checked_and_written_one_way():
    s = Situation(task="领奖励", building="领", screen=(("e1", "领取"),))
    assert check({"tool": "wait", "args": {"until": "9：00"}}, s).args == {"until": "09:00"}
    assert check({"tool": "wait", "args": {"seconds": 3}}, s).args == {"seconds": 3}
    with pytest.raises(Rejected, match="几点"):
        check({"tool": "wait", "args": {"until": "九点"}}, s)


def test_a_button_pressed_too_early_can_be_pressed_again_after_the_wait():
    early = ("点击 e1（领取）",)
    s = Situation(task="领奖励", building="领", screen=(("e1", "领取"),), done=early)
    with pytest.raises(Rejected, match="已经按过"):
        check({"tool": "click", "args": {"target": "e1"}}, s)
    ok = Situation(task="领奖励", building="领", screen=(("e1", "领取"),), done=(*early, "等到了 09:00"))
    assert check({"tool": "click", "args": {"target": "e1"}}, ok).tool == "click"
