"""卡住时换个思路：快要提醒去问用户时先问一次新对话，照着再试一次，下一次失败才提醒问；一件事只问一次、最懒的一档不问。"""
import json

from cyber_worker.automation.agent.guards.chain import Guards
from cyber_worker.automation.agent.guards.progress import Stuck
from cyber_worker.automation.agent.rethink import second_opinion as ask_once
from cyber_worker.automation.agent.state import Run, Step
from cyber_worker.engine import second_opinion
from cyber_worker.engine.ports.llm import LLMUnavailable


def fail(guards: Guards, n: int) -> list[str]:
    return [guards.stuck.after("click", f"{{'ref': 'e{i}'}}", "click 失败：没点上") for i in range(n)]


def test_the_ask_reminder_becomes_one_rethink_and_the_next_failure_asks():
    g = Guards(tries=3)
    said = fail(g, 3)
    assert said[-1] == Stuck.ASK.format(n=3) and g.wants_rethink(said[-1])
    g.rethought_once()
    again = fail(g, 1)[0]
    assert again == Stuck.ASK.format(n=4) and not g.wants_rethink(again)


def test_the_laziest_persona_asks_straight_away():
    g = Guards(tries=1)
    assert not g.wants_rethink(fail(g, 1)[0])


class Rt:
    def __init__(self, got):
        self.got, self.asked, self.touched = got, [], 0
        self.rethink = lambda goal, tried, screen: self.asked.append((goal, tried, screen)) or self.got

    def _begin(self, run, name, think):
        run.steps.append(Step(name, think))
        return run.steps[-1]

    def _touch(self):
        self.touched += 1


def test_the_idea_goes_back_to_the_model_and_shows_on_the_step():
    rt = Rt(second_opinion.Opinion("一直点的是图片不是按钮", "先滚到页面底部找「提交」按钮再点", False))
    run = Run(id="r", text="帮我把表单交了")
    note = ask_once(rt, run, ["click 失败：没点上"], (("e1", "提交说明"),))
    assert "先滚到页面底部" in note and "ask_user" in note
    assert rt.asked[0][2] == "提交说明" and run.steps[-1].name == "换个思路想想"
    assert "图片不是按钮" in run.steps[-1].think


def test_no_answer_keeps_the_old_reminder():
    run = Run(id="r", text="x")
    assert ask_once(Rt(None), run, [], ()) == "" and run.steps[-1].think == "没想出别的办法"


class Llm:
    def __init__(self, reply):
        self.reply, self.seen = reply, []

    def chat(self, messages, **kw):
        self.seen.append((messages, kw))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_rethink_asks_a_fresh_conversation_with_goal_tried_and_screen():
    llm = Llm(json.dumps({"why": "认错了", "idea": "换成右上角的菜单", "ask_user": False}))
    got = second_opinion.rethink(llm, "改头像", ["想：点头像", "click 失败"], "设置\n头像")
    assert got == second_opinion.Opinion("认错了", "换成右上角的菜单", False)
    messages, kw = llm.seen[0]
    assert len(messages) == 2 and "<goal>\n改头像" in messages[1].content and "头像" in messages[1].content
    assert kw["think"] is True
    assert second_opinion.rethink(Llm(LLMUnavailable("off")), "x", [], "") is None
    assert second_opinion.rethink(Llm(json.dumps({"why": "不知道"})), "x", [], "") is None
