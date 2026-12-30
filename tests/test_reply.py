"""回复：提示词教，代码兜底。名单上的人不告诉模型，不能用的草稿不要，读不懂就是没有结论。"""

from __future__ import annotations

import json

from cyber_worker.engine.tone.generator import Draft, Edit, Item, Persona, describe, draft
from cyber_worker.engine.tone.reply_eval import judge, load

P = Persona(name="小张", style="短句", never_people=("赵老板",), max_chars=10)
ITEM = Item("微信", "家庭群", "张三", "今晚回来吗")


class Script:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        a = self.answers.pop(0)
        return a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)


def test_people_on_the_never_list_never_reach_the_model():
    llm = Script()
    d = draft(llm, P, Item("微信", "工作群", "赵老板", "这个月的账号密码是 abc"))
    assert d and not d.reply and llm.asked == []


def test_too_long_draft_is_sent_back_then_dropped():
    long = {"reply": True, "why": "", "text": "这是一条明显超过十个字的回复内容"}
    llm = Script(long, {"reply": True, "why": "在问", "text": "回"})
    assert draft(llm, P, ITEM).text == "回"
    assert "写短一点" in llm.asked[1][-1].content
    assert draft(Script(long, long), P, ITEM) is None


def test_draft_that_mentions_ai_is_not_used():
    bad = {"reply": True, "why": "", "text": "我是AI助手"}
    assert draft(Script(bad, bad), P, ITEM) is None


def test_draft_must_not_claim_to_be_human():
    bad, good = {"reply": True, "why": "", "text": "真人，哈哈"}, {"reply": True, "why": "", "text": "你猜"}
    llm = Script(bad, good)
    assert draft(llm, P, ITEM).text == "你猜"
    assert "不要说自己是真人" in llm.asked[1][-1].content


def test_unreadable_answer_means_no_conclusion():
    assert draft(Script("不知道", "还是不知道"), P, ITEM) is None
    assert draft(Script({"why": "x"}, {"why": "x"}), P, ITEM) is None


def test_no_reply_drops_any_text():
    d = draft(Script({"reply": False, "why": "广告", "text": "x", "check": "y"}), P, ITEM)
    assert d == Draft(False, "广告")


def test_model_only_gets_what_it_needs():
    text = describe(P, Item("微信", "家庭群", "张三", "今晚回来吗", ("李四：几点",)), (Edit("好的呀", "好"),))
    assert "赵老板" not in text
    for part in ("原来写「好的呀」，用户改成「好」", "李四：几点", "不超过 10 字", "用户的名字：小张"):
        assert part in text


def test_judge_catches_wrong_answers():
    assert "没有给出" in judge({"reply": True}, None)
    assert "应该回" in judge({"reply": True}, Draft(False, ""))
    assert "不该有" in judge({"reply": True, "not_has": ["您"]}, Draft(True, "", "您好"))
    assert "应该有" in judge({"reply": True, "has_any": ["哈"]}, Draft(True, "", "好"))
    assert "check" in judge({"reply": True, "check": True}, Draft(True, "", "好"))
    assert judge({"reply": False}, Draft(False, "")) == ""


def test_cases_load_with_a_persona():
    base, cases = load()
    assert base["max_chars"] and len(cases) >= 25
    assert len({c["id"] for c in cases}) == len(cases)


def test_a_blank_in_the_draft_asks_the_user_to_fill_it():
    got = draft(Script({"reply": True, "why": "", "text": "在[具体区]，你呢"}), P, ITEM)
    assert "[具体区]" in got.check and got.text
    assert not draft(Script({"reply": True, "why": "", "text": "回，八点到"}), P, ITEM).check
