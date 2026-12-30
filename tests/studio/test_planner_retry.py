"""问模型时超时一次不算失败：本地模型可能正忙。"""

import json
from types import SimpleNamespace

import pytest

from cyber_worker.automation.live import LiveError, LiveModelDown
from cyber_worker.engine.ports.llm import LLMBusy, LLMError, LLMTooLong, LLMUnavailable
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


def fake_app(tmp_path, llm):
    config = SimpleNamespace(paths=SimpleNamespace(user_data=tmp_path), assistant=SimpleNamespace(remember=True, learn=True))
    return SimpleNamespace(llm=llm, config=config, memory_store=None, meme_store=None, lesson_store=None, class_store=None,
                           proposal_store=None, persona_store=None)


def ask(tmp_path, llm):
    app = fake_app(tmp_path, llm)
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

    app = fake_app(tmp_path, Gone(0))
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

    app = fake_app(tmp_path, Stubborn(0))
    done = ("打开 https://www.example.com/s?q=1 失败：Safari已经开着了，可能是用户自己在用的，我不碰它",)
    with pytest.raises(LiveError, match="做不下去了：Safari已经开着了"):
        planner(app)[0]("查一下", None, {}, done, ())


def test_an_old_failure_that_was_worked_around_is_not_the_reason(tmp_path):
    class Stubborn(Busy):  # 早先打开失败、后来换了别的办法；现在卡住的是别的事
        def chat(self, *_a, **_k):
            return '{"think": "再开一次", "tool": "open", "args": {"target": "https://www.example.com/s?q=1"}}'

    app = fake_app(tmp_path, Stubborn(0))
    done = ("打开 https://www.example.com/s?q=1 失败：Safari已经开着了", "打开 https://www.bilibili.com",
            "按 Escape（画面没有变化）")
    with pytest.raises(LiveError, match="没想出来"):
        planner(app)[0]("查一下", None, {}, done, ())


@pytest.mark.parametrize(("status", "said", "fix"), [
    (401, "密钥", "重新贴"), (403, "密钥", "重新贴"), (404, "模型用不了", "重新选"), (500, "出了点问题", "过一会儿")])
def test_a_wrong_setting_says_which_one_and_where(tmp_path, status, said, fix):
    """设置不对等多久都没用：说清是密钥还是模型、去哪改；服务自己出错才说过会儿再试。"""
    class Refused(Busy):
        def chat(self, *_a, **_k):
            raise LLMError(f"模型服务报错（{status}）：http://10.0.0.5:8080 invalid", status)

    with pytest.raises(LiveError, match=said) as got:
        ask(tmp_path, Refused(0))
    assert fix in got.value.hint and "设置 › 模型服务" in got.value.hint and "10.0.0.5" not in str(got.value)


class _Overthinks(Busy):
    """想的时候总想不完，不想就能直接写。"""

    def __init__(self, tool, args):
        super().__init__(0)
        self.tool, self.args, self.thinks = tool, args, []

    def chat(self, _messages, **kw):
        self.thinks.append(kw.get("think"))
        if kw.get("think") and len(self.thinks) == 1:
            raise LLMTooLong("模型想了 150 秒还没想完")
        return json.dumps({"think": "好", "tool": self.tool, "args": self.args}, ensure_ascii=False)


def test_after_an_unfinished_think_it_writes_the_answer_directly(tmp_path):
    llm = _Overthinks("fail", {"reason": "做不了"})
    assert ask(tmp_path, llm).tool == "fail" and llm.thinks == [True, False]


def test_acting_on_the_screen_is_still_thought_through(tmp_path):
    llm = _Overthinks("open", {"target": "记事本"})
    assert ask(tmp_path, llm).tool == "open" and llm.thinks == [True, False, True]


def test_what_was_thought_so_far_is_handed_to_the_second_ask(tmp_path):
    seen = []

    class Cut(Busy):
        def chat(self, messages, **kw):
            seen.append(messages[-1].content)
            if len(seen) == 1:
                raise LLMTooLong("模型想了 150 秒还没想完", thought="第一档算出来是 1234")
            return '{"think": "好", "tool": "fail", "args": {"reason": "做不了"}}'

    assert ask(tmp_path, Cut(0)).tool == "fail" and "1234" in seen[1] and "别从头再想" in seen[1]
