"""一看就要动手的话先用短问分流；页面没看到尽头时先问没看的要不要紧。"""
from __future__ import annotations

from types import SimpleNamespace as NS

from cyber_worker.automation.agent.guards import finish
from cyber_worker.engine import planner, unseen_rest
from cyber_worker.engine.planner import Situation
from cyber_worker.engine.ports.llm import LLMUnavailable
from cyber_worker.engine.work_gate import CAREFUL, COUNT, YES, sort_out


class Model:
    def __init__(self, says: str) -> None:
        self.says, self.asked = says, []

    def chat(self, messages, **_kw) -> str:
        self.asked.append(messages[-1].content)
        if self.says == "断了":
            raise LLMUnavailable("连不上")
        return self.says


def test_only_a_plain_yes_goes_straight_to_work():
    assert sort_out(Model("动手"), "在手机上打开天气，看看明天下不下雨")
    assert not sort_out(Model("其他"), "今天被老板说了一顿，心里不舒服")
    assert not sort_out(Model("断了"), "在手机上打开天气，看看明天下不下雨")
    assert sort_out(Model("先查。"), "两种清洁剂能混着用吗") == CAREFUL
    assert sort_out(Model("动手"), "提醒我八点交水电费") == YES
    assert sort_out(Model("要算"), "四个人合租 5200，主卧多出两成，各出多少") == COUNT
    short = Model("动手")
    assert not sort_out(short, "你好呀") and not short.asked


def test_the_rest_matters_unless_the_model_says_it_does_not():
    said = ("挑最便宜的一趟", "最便宜的是 7 点那趟", "点「车次」\n往上划")
    assert unseen_rest.matters(Model('{"page": "列表", "need": "比", "got": true, "sorted": ""}'), *said)
    assert not unseen_rest.matters(Model('{"page": "详情", "need": "内容", "got": true, "sorted": ""}'), *said)
    assert unseen_rest.matters(Model('{"page": "详情", "need": "内容", "got": false, "sorted": ""}'), *said)
    by_price = Model('{"page": "列表", "need": "比", "got": true, "sorted": "点「价格从低到高」"}')
    assert not unseen_rest.matters(by_price, "哪个最便宜", "第一个", "点「搜索」\n点「价格从低到高」")
    assert unseen_rest.matters(by_price, "哪个最便宜", "第一个", "点「搜索」")  # 没做过的排序不算
    ends_in_detail = Model('{"page": "详情", "need": "比", "got": true, "sorted": ""}')
    assert not unseen_rest.matters(ends_in_detail, *said) and unseen_rest.matters(ends_in_detail, *said, True)
    assert not unseen_rest.matters(Model('{"page": "详情", "need": "内容", "got": false, "sorted": ""}'), *said, True)
    assert unseen_rest.matters(Model("断了"), *said) and unseen_rest.matters(None, *said)


def test_a_page_seen_far_enough_is_not_sent_back_and_not_asked_twice():
    asked = []
    rt = NS(unseen_rest=lambda *a: bool(asked.append(a)))
    run = NS(text="未来三天哪天最适合出门", steps=[NS(name="打开天气"), NS(name="往上划")])
    st = NS(once=set(), steers=[], done=["滚动 down（手指往上划）"])
    assert not finish.rest_matters(rt, run, st, "明天最适合")
    assert not finish.rest_matters(rt, run, st, "明天最适合")
    assert len(asked) == 1 and "往上划" in asked[0][2]


def test_a_question_that_could_do_harm_cannot_be_answered_before_anything_was_looked_up():
    run = NS(text="这两种清洁剂能混着用吗", steps=[], sources=NS(items=[]))
    done = [planner.CAREFUL]
    s = Situation(task=run.text, done=done)
    assert planner.look_first(run.text, done) and finish.nothing_looked_up(run, done)
    assert not planner.thinks_first(s) and "直接 web_search" in planner.describe(s)
    assert "先 read_file 读那份" in planner.describe(s)  # 问的是他自己那份文件：不拿里面的名字上网搜
    assert not planner.look_first(run.text, [])
