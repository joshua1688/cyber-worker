"""登录先扫码：画面上还有没点开过的扫码入口，就先不问账号密码。"""
import pytest

from cyber_worker.engine.planner import Rejected, Situation, check

ASK = {"tool": "ask_user", "think": "要登录", "args": {"question": "要登录才能看，怎么登？", "secrets": ["账号", "密码"]}}


def at(*texts, done=("打开 某网站",)):
    return Situation(task="看看我的订单到哪了", building="看订单", done=done,
                     screen=tuple((f"e{i}", t) for i, t in enumerate(texts)))


@pytest.mark.parametrize("way", ["其他登录方式", "更多登录方式"])
def test_a_way_to_the_code_is_opened_first(way):
    with pytest.raises(Rejected, match=way):
        check(ASK, at("手机号", way))
    assert check(ASK, at("手机号", way, done=(f"点 e1（{way}）",))).tool == "ask_user"


def test_no_way_to_a_code_or_code_already_given():
    assert check(ASK, at("手机号", "获取验证码")).tool == "ask_user"
    assert check({**ASK, "args": {**ASK["args"], "qr": True}}, at("扫码登录")).tool == "ask_user"


def test_saying_there_is_a_code_does_not_count_while_the_form_is_still_there():
    ask = {**ASK, "args": {**ASK["args"], "qr": True}}
    form = ("其他登录方式", "输入框：账号名/邮箱/手机号", "输入框：请输入登录密码")
    with pytest.raises(Rejected, match="其他登录方式"):
        check(ask, at(*form))
    assert check(ask, at(*form, done=("点「其他登录方式」",))).tool == "ask_user"


def test_paying_is_not_a_login():
    pay = {**ASK, "args": {"question": "付款这一步你来", "takeover": True}}
    assert check(pay, at("更多方式", "确认付款")).tool == "ask_user"


def test_ways_are_listed_by_convenience_without_repeats():
    args = {"question": "要登录才能搜，怎么登？", "secrets": ["账号", "验证码"], "takeover": True,
            "options": [{"title": "手机号+短信验证码登录"}, {"title": "密码登录"}, {"title": "不登了"}]}
    got = check({"tool": "ask_user", "args": args}, at("手机号")).args["options"]
    assert [o["title"] for o in got] == ["告诉你账号、验证码，你来填", "告诉你账号、密码，你来填", "我来操作", "不登了"]
    assert [bool(o.get("recommend")) for o in got] == [True, False, False, False]


def at_hidden(*texts):
    s = at(*texts)
    from dataclasses import replace
    return replace(s, screen_note="这一页应用不让截屏：投屏和截图都是黑的")


def test_a_screenshot_blocked_login_page_offers_the_web_version():
    args = {"question": "淘宝要登录才能搜，怎么登？", "secrets": ["账号", "验证码"], "takeover": True,
            "options": [{"title": "不登了"}]}
    got = [o["title"] for o in check({"tool": "ask_user", "args": args}, at_hidden("手机号")).args["options"]]
    assert got == ["告诉你账号、验证码，你来填", "我在设备上自己登", "不登了", "改用网页版"]
    # 页面能截屏时不硬塞这一项
    plain = [o["title"] for o in check({"tool": "ask_user", "args": args}, at("手机号")).args["options"]]
    assert "改用网页版" not in plain


def test_the_web_option_is_not_duplicated():
    args = {"question": "要登录，怎么登？", "secrets": ["账号", "验证码"],
            "options": [{"title": "在电脑上用网页版登录"}]}
    got = [o["title"] for o in check({"tool": "ask_user", "args": args}, at_hidden("手机号")).args["options"]]
    assert sum("网页" in t for t in got) == 1


def test_how_to_log_in_is_a_new_question_at_a_new_place():
    old = "问了用户「淘宝 App 要登录才能搜，怎么登？」，用户回答：直接去网站查"
    ask = {**ASK, "args": {**ASK["args"], "question": "淘宝网页要登录才能搜，怎么登？"}}
    assert check(ask, at("手机号", done=("打开 淘宝", old, "打开 https://taobao.com"))).tool == "ask_user"
    with pytest.raises(Rejected, match="问过"):
        check(ask, at("手机号", done=("打开 淘宝", old)))
