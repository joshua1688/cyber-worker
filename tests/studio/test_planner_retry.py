"""问模型时超时一次不算失败：本地模型可能正忙。"""

from types import SimpleNamespace

import pytest

from cyber_worker.engine.ports.llm import LLMBusy, LLMTooLong, LLMUnavailable
from cyber_worker.flow.live import LiveError, LiveModelDown
from cyber_worker.studio.server import planner


class Busy:
    model = "m"

    def __init__(self, fails: int):
        self.fails, self.calls = fails, 0

    def chat(self, *_a, **_k):
        self.calls += 1
        if self.calls <= self.fails:
            raise LLMUnavailable("timed out")
        return '{"think": "好", "tool": "fail", "args": {"reason": "做不了"}}'


def ask(tmp_path, llm):
    app = SimpleNamespace(llm=llm, config=SimpleNamespace(paths=SimpleNamespace(user_data=tmp_path),
                                                          assistant=SimpleNamespace(remember=True, learn=True)),
                          memory_store=None, lesson_store=None, class_store=None, proposal_store=None)
    return planner(app)[0]("打开记事本", None, {}, (), ())


def test_one_timeout_is_tried_again(tmp_path):
    llm = Busy(1)
    assert ask(tmp_path, llm).tool == "fail"
    assert llm.calls == 2


def test_two_timeouts_say_so(tmp_path):
    llm = Busy(2)
    with pytest.raises(LiveError, match="连不上") as got:
        ask(tmp_path, llm)
    assert not isinstance(got.value, LiveModelDown)  # 一开始就连不上：马上说，不等


def test_a_busy_or_restarting_server_is_waited_for(tmp_path):
    class Loading(Busy):
        def chat(self, *_a, **_k):
            raise LLMBusy("Loading model")

    with pytest.raises(LiveModelDown, match="正忙"):
        ask(tmp_path, Loading(0))


def test_losing_a_server_that_answered_in_this_task_is_waited_for(tmp_path):
    class Gone(Busy):
        def chat(self, *_a, **_k):
            self.calls += 1
            if self.calls > 1:
                raise LLMUnavailable("connection refused")
            return '{"think": "好", "tool": "fail", "args": {"reason": "做不了"}}'

    app = SimpleNamespace(llm=Gone(0), config=SimpleNamespace(paths=SimpleNamespace(user_data=tmp_path),
                                                               assistant=SimpleNamespace(remember=True, learn=True)),
                          memory_store=None, lesson_store=None, class_store=None, proposal_store=None)
    ask_ = planner(app)[0]
    assert ask_("打开记事本", None, {}, (), ()).tool == "fail"
    with pytest.raises(LiveModelDown):
        ask_("打开记事本", None, {}, (), ())


def test_thinking_too_long_asks_again_and_says_hurry(tmp_path):
    asked = []

    class Slow(Busy):
        def chat(self, messages, **kw):
            asked.append((messages, kw))
            self.calls += 1
            if self.calls == 1:
                raise LLMTooLong("模型想了 150 秒还没想完")
            return '{"think": "好", "tool": "fail", "args": {"reason": "做不了"}}'

    assert ask(tmp_path, Slow(0)).tool == "fail"
    assert "不要想太久" in asked[1][0][-1].content and asked[1][1]["temperature"] > 0


def test_giving_up_after_a_dead_end_tells_the_real_reason(tmp_path):
    class Stubborn(Busy):  # 打开失败了还一遍遍原样再开：每次都被拦
        def chat(self, *_a, **_k):
            return '{"think": "再开一次", "tool": "open", "args": {"target": "https://www.example.com/s?q=1"}}'

    app = SimpleNamespace(llm=Stubborn(0), config=SimpleNamespace(paths=SimpleNamespace(user_data=tmp_path),
                                                                   assistant=SimpleNamespace(remember=True, learn=True)),
                          memory_store=None, lesson_store=None, class_store=None, proposal_store=None)
    done = ("打开 https://www.example.com/s?q=1 失败：Safari已经开着了，可能是用户自己在用的，我不碰它",)
    with pytest.raises(LiveError, match="做不下去了：Safari已经开着了"):
        planner(app)[0]("查一下", None, {}, done, ())


def test_an_old_failure_that_was_worked_around_is_not_the_reason(tmp_path):
    class Stubborn(Busy):  # 早先打开失败、后来换了别的办法；现在卡住的是别的事
        def chat(self, *_a, **_k):
            return '{"think": "再开一次", "tool": "open", "args": {"target": "https://www.example.com/s?q=1"}}'

    app = SimpleNamespace(llm=Stubborn(0), config=SimpleNamespace(paths=SimpleNamespace(user_data=tmp_path),
                                                                   assistant=SimpleNamespace(remember=True, learn=True)),
                          memory_store=None, lesson_store=None, class_store=None, proposal_store=None)
    done = ("打开 https://www.example.com/s?q=1 失败：Safari已经开着了", "打开 https://www.bilibili.com",
            "按 Escape（画面没有变化）")
    with pytest.raises(LiveError, match="没想出来"):
        planner(app)[0]("查一下", None, {}, done, ())
