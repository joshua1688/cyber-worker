"""花钱的那一下只能用户自己按：点、照样子点、用键盘按都不行。"""
import pytest

from cyber_worker.engine.planner import Rejected, Situation, check


def at(*texts):
    return Situation(task="帮我们组订饭", building="订饭", done=("打开 订饭",),
                     screen=tuple((f"e{i}", t) for i, t in enumerate(texts)))


def key(name):
    return {"tool": "press_key", "think": "提交", "args": {"key": name}}


@pytest.mark.parametrize("button", ["提交订单", "立即支付 ¥114", "确认付款", "去支付", "付款 ¥20.00"])
def test_the_keyboard_cannot_press_a_pay_button(button):
    for name in ("Enter", "回车", "Space"):
        with pytest.raises(Rejected, match="付"):
            check(key(name), at("番茄鸡蛋饭", button))
    assert check(key("Tab"), at("番茄鸡蛋饭", button)).tool == "press_key"


@pytest.mark.parametrize("other", ["支付方式", "支付宝", "转账", "订单详情"])
def test_words_that_only_mention_money_do_not_stop_it(other):
    assert check(key("Enter"), at("番茄鸡蛋饭", other)).tool == "press_key"


def test_enter_in_a_search_box_still_searches():
    assert check(key("Enter"), at("输入框（已选中）：搜索菜名", "提交订单")).tool == "press_key"


def test_clicking_by_looks_is_stopped_too():
    with pytest.raises(Rejected, match="提交订单"):
        check({"tool": "click_look", "think": "提交", "args": {"look": "右下角的提交订单按钮"}}, at("番茄鸡蛋饭"))
