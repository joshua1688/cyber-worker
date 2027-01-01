"""模型自己拼的表单：写法检查（engine）、问用户、把填好的交回去。"""
from types import SimpleNamespace as NS

import pytest

from cyber_worker.automation.agent.tools import ask_form
from cyber_worker.engine.planner.situation import Rejected
from cyber_worker.engine.planner.tools.control import _ask_user_form

MIX = [{"type": "callout", "text": "只收整箱"}, {"type": "text", "label": "收货人", "required": True},
       {"type": "number", "label": "几箱", "value": 2, "min": 1}, {"type": "toggle", "label": "要发票"}]


def made(fields, **more):
    s = NS(done=[], actions="", screen=[], screen_note="", task="", steers=[])
    return _ask_user_form("ask_user", {"question": "填一下", "fields": fields, **more}, s)


def asked(args, *replies):
    seen, left = [], iter(replies)

    def wait(run, question, options, fields):
        seen.append(question)
        return next(left)
    return ask_form.ask(NS(_wait_answer=wait), None, args["question"], args["options"], args["fields"]), seen


def test_the_model_mixes_shown_blocks_and_inputs_in_its_own_order():
    got = made(MIX)
    assert [next(iter(f)) for f in got["fields"]] == ["show", "type", "type", "type"]
    assert [o["title"] for o in got["options"]] == ["确定", "先不做"]
    words = ask_form.in_words("填一下", got["fields"])
    assert "只收整箱" in words and "几箱：2" in words


def test_answers_come_back_with_every_value():
    said, _ = asked(made(MIX), "确定\n收货人：张三\n要发票：要")
    assert said == "确定\n收货人：张三\n几箱：2\n要发票：要"


def test_a_required_one_left_empty_is_asked_again_keeping_the_rest():
    said, seen = asked(made(MIX), "确定\n几箱：5", "确定\n收货人：张三")
    assert "还差：收货人" in seen[1] and "几箱：5" in said


def test_the_other_button_and_free_words():
    assert asked(made(MIX), "先不做")[0] == "先不做"
    assert asked(made(MIX), "你先等等")[0] == "你先等等"
    assert asked(made(MIX), None)[0] is None


@pytest.mark.parametrize(("fields", "more", "why"), [
    ([{"type": "text", "label": "登录密码"}], {}, "secrets"), ([{"type": "slider", "label": "多少"}], {}, "第 1 个"),
    ([{"type": "text", "text": "只是看看"}], {}, "没有要填的"), ([{"type": "text", "label": "甲"}], {"confirm": "x"}, "分两次问"),
    ([{"type": "text", "label": "甲"}, {"type": "images", "images": [{"capture": "x"}]}], {}, "先用 show"),
    ([{"type": "choice", "label": "甲", "options": ["一"]}], {}, "至少要有两项")])
def test_what_is_written_wrong_says_how_to_fix_it(fields, more, why):
    with pytest.raises(Rejected, match=why):
        made(fields, **more)


def test_one_single_choice_is_an_ordinary_question():
    got = made([{"type": "choice", "label": "哪种", "options": ["大", "小"]}])
    assert "fields" not in got and [o["title"] for o in got["options"]] == ["大", "小"]
