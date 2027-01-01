"""几种做法比能领多少：每一种都按它那一年的最低年限核对。"""
import datetime
import json
from types import SimpleNamespace

from cyber_worker.automation.agent.context import TaskState
from cyber_worker.automation.agent.guards.finish import add_sum_note, before_finish
from cyber_worker.engine.cite import Sources
from cyber_worker.engine.eligibility import flaw, unfit
from cyber_worker.engine.ports.llm import LLMUnavailable

ASK = "估一估退休后每个月能领多少养老金：1978 年生，女，交了 12 年"
RULE = "2025–2029 年退休仍是 15 年；2030 年起每年加 6 个月，到 20 年"
ANSWER = f"最低缴费年限：{RULE}。\n| 只交满 15 年就停 | 55 岁 | 1474 元 |\n| **交到 21 年** | 57 岁 | 2105 元 |"
GATE = {"quote": RULE, "base": 15, "unit": "年", "since": 2030, "step": 0.5, "max": 20}
OPTIONS = [{"name": "只交满 15 年就停", "gate": 1, "have": 15, "age": 55, "year": None},
           {"name": "交到 21 年", "gate": 1, "have": 21, "age": 57.3, "year": None}]


class FakeLLM:
    def __init__(self, raw):
        self.raw, self.asks = raw, 0

    def chat(self, messages, **kw):
        self.asks += 1
        if isinstance(self.raw, Exception):
            raise self.raw
        return json.dumps(self.raw, ensure_ascii=False)


def test_each_option_is_held_to_the_rule_of_its_own_year():
    got = flaw(FakeLLM({"gates": [GATE], "options": OPTIONS}), ASK, ANSWER)
    assert got and "2033 年办，那年最少要 17 年" in got[0] and "21 年」" not in got[0]


def test_a_rule_that_rises_by_an_unknown_amount_still_rules_out_the_old_minimum():
    raw = {"gates": [{**GATE, "step": None}], "options": OPTIONS}
    assert "比 15 年高" in unfit(ASK, ANSWER, raw)[0] and len(unfit(ASK, ANSWER, raw)) == 1


def test_what_cannot_be_proved_is_let_through():
    assert unfit(ASK, ANSWER, {"gates": [{**GATE, "quote": "没写过的规则"}], "options": OPTIONS}) == []
    assert unfit("能领多少", ANSWER, {"gates": [GATE], "options": OPTIONS}) == []  # 不知道哪年办
    assert unfit(ASK, ANSWER.replace("1474 元", "领不了"), {"gates": [GATE], "options": OPTIONS}) == []
    assert unfit(ASK, ANSWER, {"gates": [GATE], "options": [{"name": "别的", "gate": 1, "have": 1, "age": 55}, "乱写"]}) == []
    assert flaw(FakeLLM(LLMUnavailable("连不上")), ASK, ANSWER) is None


def test_other_questions_are_not_asked_about():
    llm = FakeLLM({})
    assert flaw(llm, "买房贷 120 万每月还多少", ANSWER) is None and not llm.asks


def test_any_condition_that_can_be_compared_counts_not_only_years():
    answer = ("公积金要连续缴满 6 个月才能贷，余额至少 2 万元。\n"
              "| 现在就贷 | 已缴 4 个月 | 余额 3 万 | 能贷 40 万 |\n"
              "| 再等两个月 | 6 个月 | 余额 3.4 万 | 能贷 45 万 |\n| 先提取再贷 | 6 个月 | 余额 1 万 | 能贷 15 万 |")
    gates = [{"quote": "连续缴满 6 个月才能贷", "base": 6, "unit": "个月"},
             {"quote": "余额至少 2 万元", "base": 20000, "unit": "元"}]
    rows = [("现在就贷", 4, 30000), ("再等两个月", 6, 34000), ("先提取再贷", 6, 10000)]
    options = [{"name": n, "gate": g, "have": h} for n, *have in rows for g, h in enumerate(have, 1)]
    got = unfit("我能贷多少", answer, {"gates": gates, "options": options})
    assert got == ["「现在就贷」最少要 6 个月，这种做法只有 4 个月", "「先提取再贷」最少要 20000 元，这种做法只有 10000 元"]
    assert unfit("我能贷多少", answer, {"gates": gates, "options": [{"name": "现在就贷", "gate": 3, "have": 1}]}) == []


def test_a_budget_is_not_a_minimum_and_a_misread_rise_is_not_used():
    answer = "你的预算 5 万元。\n| 公立 | 3.6 万元 |"
    raw = {"gates": [{"quote": "预算 5 万元", "base": 50000, "unit": "元"}],
           "options": [{"name": "公立", "gate": 1, "have": 36000}]}
    assert unfit("能报多少", answer, raw) == []
    misread = {"gates": [{**GATE, "step": 1}], "options": [{**OPTIONS[1], "have": 18}]}
    assert unfit(ASK, ANSWER, misread) == []  # 写的是加 6 个月，不是加 1 年
    final = {"gates": [{**GATE, "base": 20}], "options": [{**OPTIONS[0], "have": 20}, {**OPTIONS[1], "have": 17}]}
    assert unfit(ASK, ANSWER, final) == []  # 20 年是涨到头才要的，2035 年还没到那么高


def test_the_final_height_of_a_rising_minimum_is_not_asked_of_earlier_years():
    answer = ANSWER + "\n最低年限以后每年加一点，涨到 **20** 年为止。"
    capped = {"gates": [{"quote": "最低年限以后每年加一点", "base": 20, "unit": "年"}], "options": [{**OPTIONS[0], "have": 18}]}
    assert unfit(ASK, answer, capped) == []


def test_an_option_that_cannot_be_reached_in_time_is_turned_down():
    today = datetime.date(2026, 12, 27)
    answer = "考证要满 5 年经验，2028 年报名和 2030 年报名都行。"
    gate = {"quote": "满 5 年经验", "base": 5, "unit": "年", "now": 1}
    options = [{"name": "2028 年报名", "gate": 1, "have": 5, "year": 2028},
               {"name": "2030 年报名", "gate": 1, "have": 5, "year": 2030}]
    got = unfit("我干了 1 年，什么时候能考", answer, {"gates": [gate], "options": options}, today)
    assert got == ["「2028 年报名」现在才 1 年，到 2028 年最多 4 年，凑不够 5 年"]
    assert unfit("我什么时候能考", answer, {"gates": [{**gate, "now": None}], "options": options}, today) == []


def test_a_minimum_quoted_for_one_year_is_the_minimum_of_that_year():
    answer = "2035 年退休要至少 18 年，2030 年起逐年加。\n| 交 18 年 | 1600 元 |\n| 交 17 年 | 1500 元 |\n| 早退 | 1400 元 |"
    gate = {"quote": "2035 年退休要至少 18 年", "base": 18, "unit": "年", "since": 2030, "step": 0.5, "max": 20}
    options = [{"name": "交 18 年", "gate": 1, "have": 18, "year": 2035},
               {"name": "交 17 年", "gate": 1, "have": 17, "year": 2035},
               {"name": "早退", "gate": 1, "have": 16, "year": 2031}]
    got = unfit("能领多少", answer, {"gates": [gate], "options": options})
    assert got == ["「交 17 年」2035 年办，那年最少要 18 年，这种做法只有 17 年"]


def test_an_answer_sent_back_for_a_condition_is_checked_once_more():
    """第一次退回后常常只改了表：再核一次，还不够就再退；第三次放行。"""
    answers = []

    def check(text, whole):
        answers.append(whole)
        return ("条件不够", "写的数拿不到")
    run = SimpleNamespace(text="能领多少", steps=[], task=True, cards=[], found=None, sources=Sources(), talk=[], asks=[])
    st = TaskState(held={}, stop=None, done=["读到"], driver=SimpleNamespace(borrowed=lambda: []))
    rt = SimpleNamespace(keep_display=False, _history=[], _video_facts=lambda: [], eligibility=check)
    c = SimpleNamespace(run=run, task=st, seen=[], args={})
    said = "年限不够领不了，补上以后按现在的标准一个月大约拿得到这些，具体以那边算的为准"
    assert before_finish(rt, c, said, said) == before_finish(rt, c, said, said) == "条件不够"
    assert before_finish(rt, c, said, said) is None and len(answers) == 2


def test_a_draft_handed_in_unchanged_is_not_sent_back_twice():
    run = SimpleNamespace(text="能领多少", steps=[], task=True, cards=[], found=None, sources=Sources(), talk=[], asks=[],
                          sent_back="")
    st = TaskState(held={}, stop=None, done=["读到 1198"], driver=SimpleNamespace(borrowed=lambda: []))
    rt = SimpleNamespace(keep_display=False, _history=[], _video_facts=lambda: [], eligibility=lambda *_: None)
    said = "按最低基数交，每个月大约 1198 元"
    c = SimpleNamespace(run=run, task=st, seen=[], args={"result": said})
    assert "够不够条件" in before_finish(rt, c, said, said)
    run.sent_back = said
    assert before_finish(rt, c, said, said) is None


def test_a_new_draft_with_a_new_wrong_sum_is_caught_too():
    """第一稿为别的事退回，改出来的新稿才算错：照样查；一直不改的，对的数写在最后。"""
    run = SimpleNamespace(text="预算 500 挑三样", steps=[], task=True, cards=[], found=None, sources=Sources(), talk=[], asks=[])
    st = TaskState(held={}, stop=None, done=["读到 179 268 100 447"], driver=SimpleNamespace(borrowed=lambda: []))
    rt = SimpleNamespace(keep_display=False, _history=[], _video_facts=lambda: [], eligibility=lambda *_: None)
    c = SimpleNamespace(run=run, task=st, seen=[], args={})
    st.once |= {"review", "content", "content_again"}
    bad = "三样都买，179 + 268 + 100 = 447 元，护腰带和钓箱是刚需，伞是锦上添花，加起来在预算里。"
    assert "547" in before_finish(rt, c, bad, bad) and "547" in before_finish(rt, c, bad, bad)
    assert before_finish(rt, c, bad, bad) is None
    good = bad.replace("447", "547")
    assert add_sum_note(bad).endswith("应该是 547，不是 447。") and add_sum_note(good) == good
