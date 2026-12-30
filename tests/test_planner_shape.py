"""模型把工具调用写偏了：写在哪都认得出来；真写坏了退回时教它怎么写，不让整件事失败。"""
import json

import pytest
from planner_fakes import Script

from cyber_worker.engine.planner import Situation, check, plan
from cyber_worker.engine.planner.conversation import Conversation
from cyber_worker.engine.planner.situation import Rejected
from cyber_worker.infra.llm.client import _written_call

SCREEN = Situation(task="填验证码", screen=(("e3", "输入框："), ("e4", "提交验证")))
LIST = [{"tool": "type", "args": {"target": "e3", "text": "0408"}}, {"tool": "click", "args": {"target": "e4"}}]


@pytest.mark.parametrize("call", [
    {"tool": "steps", "args": {"list": LIST}},
    {"tool": "steps", "list": LIST},
    {"tool": "steps", "args": LIST},
    {"tool": "steps", "args": json.dumps({"list": LIST})},
    {"tool": "steps", "args": {"list": json.dumps(LIST)}},
    {"tool": "steps", "args": {"steps": LIST}},
    {"tool": "steps", "args": {"list": [{"tool": "type", "target": "e3", "text": "0408"}, {"tool": "click", "target": "e4"}]}},
])
def test_steps_written_in_odd_places_are_still_read(call):
    d = plan(Script({"think": "填好提交", **call}), SCREEN, retries=0)
    assert d is not None and d.tool == "steps" and d.args["list"] == LIST
    tool, args = _written_call(json.dumps({"think": "填好提交", **call}, ensure_ascii=False))  # 写成字的调用也一样
    assert tool == "steps" and check({"tool": tool, "args": args}, SCREEN).args["list"] == LIST


def test_an_unfinished_call_is_not_taken_for_one_of_its_steps():
    text = json.dumps({"tool": "steps", "args": {"list": LIST}})
    assert _written_call(text[:-3]) is None
    assert _written_call("先想想 {变量} " + text)[0] == "steps"


def test_empty_steps_get_an_example_then_one_step_at_a_time():
    llm = Script({"tool": "steps", "args": {}}, {"tool": "steps", "args": {}}, LIST[0])
    convo = Conversation()
    d = plan(llm, SCREEN, convo=convo)
    assert d is not None and d.tool == "type"
    told = [m.content for m in convo.messages if m.role == "tool"]
    assert '"list": [{"tool": "type"' in told[0] and "不要用 steps" not in told[0]
    assert "不要用 steps" in told[1]


def test_broken_arguments_say_so():
    with pytest.raises(Rejected, match="不是完整的 JSON"):
        check({"tool": "click", "args": {"_bad": '{"target": "e4'}}, SCREEN)


GONE = {"tool": "click", "args": {"target": "e99"}}


def test_the_same_refusal_again_asks_for_something_different_then_gives_a_last_chance():
    llm = Script(GONE, GONE, GONE, {"tool": "fail", "args": {"reason": "提交按钮不见了"}})
    convo, refused = Conversation(), []
    d = plan(llm, SCREEN, convo=convo, refused=refused)
    assert d is not None and d.tool == "fail"
    told = [m.content for m in convo.messages if m.role == "tool"]
    assert "同样通不过" not in told[0] and "同样通不过" in told[1] and "ask_user" in told[2]
    assert refused == [{"tool": "click", "args": {"target": "e99"}}] * 3


def test_the_last_chance_still_obeys_the_rules():
    assert plan(Script(GONE, GONE, GONE, GONE), SCREEN) is None


def test_forgetting_to_answer_an_interjection_does_not_stop_the_task():
    s = Situation(task="填验证码", screen=SCREEN.screen, new_words=("到哪了",))
    d = plan(Script(LIST[1], LIST[1]), s)
    assert d is not None and d.tool == "click"
