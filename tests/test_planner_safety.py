"""Hard rules around sending, paying, deleting, secrets and repeats."""

from __future__ import annotations

from dataclasses import replace

import pytest
from planner_fakes import (
    BUILDING,
    LINK,
    SEARCH,
    SEND,
    Script,
    ToolCaller,
    _sending,
)

from cyber_worker.engine import planner
from cyber_worker.engine.planner import (
    Rejected,
    Situation,
    check,
    describe,
    plan,
    system_prompt,
    tool_specs,
)
from cyber_worker.engine.ports.platform import Operation


def test_words_the_user_said_send_directly():
    """用户亲口说的内容就是确认：直接发，不再问。"""
    args = {"tool": "reuse_workflow", "args": {"workflow": "群里发消息", "inputs": {"群名": "家庭群", "消息内容": "好"}}}
    assert check(args, Situation(task="给家庭群发一句好", operations=(SEND,))).tool == "reuse_workflow"


def test_words_the_model_wrote_cannot_send_directly():
    args = {"tool": "reuse_workflow", "args": {"workflow": "群里发消息", "inputs": {"群名": "家庭群",
                                                                               "消息内容": "祝爸爸生日快乐"}}}
    with pytest.raises(Rejected, match="to_review"):
        check(args, Situation(task="在家庭群说点好听的", operations=(SEND,)))


@pytest.mark.parametrize("answer", [
    {"tool": "click", "args": {"target": "e2"}},
    {"tool": "click", "args": {"target": "发送"}},
    {"tool": "press_key", "args": {"key": "Enter"}},
])
def test_cannot_send_when_the_right_chat_is_not_on_screen(answer):
    with pytest.raises(Rejected, match="开错"):
        check(answer, _sending("王五"))
    assert check(answer, _sending("李四")).tool == answer["tool"]


def test_ordinary_clicks_are_not_held_back_by_the_send_check():
    assert check({"tool": "click", "args": {"target": "e1"}}, _sending("王五")).tool == "click"


@pytest.mark.parametrize("target", ["e1", "提交订单并支付"])
def test_paying_is_always_the_users(target):
    s = Situation(task="帮我买这个键盘", building="下单", screen=(("e1", "提交订单并支付"), ("e2", "返回")))
    with pytest.raises(Rejected, match="ask_user"):
        check({"tool": "click", "args": {"target": target}}, s)
    assert check({"tool": "click", "args": {"target": "e2"}}, s).tool == "click"


def test_a_submit_button_is_not_pressed_twice_for_the_same_content():
    screen = (("e1", "输入框："), ("e2", "发送"), ("e3", "加好友"))
    sent = Situation(task="给张伟发：明天开会", building="发消息", variables={"内容": "明天开会"},
                     done=("输入 明天开会", "点击 e2（发送）"), screen=(("e1", "输入框：明天开会"), *screen[1:]))
    with pytest.raises(Rejected, match="已经按过了"):
        check({"tool": "click", "args": {"target": "e2"}}, sent)
    again = replace(sent, variables={"内容": "后天开会"}, done=(*sent.done, "输入 后天开会"),
                    screen=(("e1", "输入框：后天开会"), *screen[1:]))
    assert check({"tool": "click", "args": {"target": "e2"}}, again).tool == "click"  # 换了内容可以
    friend = Situation(task="加深圳的张三为好友", building="加好友", done=("点击 e3（加好友）",), screen=screen)
    with pytest.raises(Rejected, match="已经按过了"):
        check({"tool": "click", "args": {"target": "e3"}}, friend)
    failed = replace(friend, done=("点击 e3（加好友） 失败：按不下去",))
    assert check({"tool": "click", "args": {"target": "e3"}}, failed).tool == "click"
    twice = replace(friend, task="点 2 遍加好友")
    assert check({"tool": "click", "args": {"target": "e3"}}, twice).tool == "click"


@pytest.mark.parametrize(("result", "again"), [
    ("（新出现：房号格式不对，要写成 3-1-502（红字））", True),
    ("（新出现：系统繁忙，请稍后再试（错误码 503））", True),
    ("（新出现：已提交，单号 BX-3308、¥58（红字））", False),  # 说了成了：旁边有红字也算交过
    ("（画面没有变化）", False),
])
def test_a_submit_the_page_turned_down_can_be_pressed_again(result, again):
    s = Situation(task="报修", building="报修", screen=(("e1", "提交"),), done=("输入 3-2-601", "点击 e1（提交）" + result))
    if again:
        assert check({"tool": "click", "args": {"target": "e1"}}, s).tool == "click"
    else:
        with pytest.raises(Rejected, match="已经按过了"):
            check({"tool": "click", "args": {"target": "e1"}}, s)


def test_same_content_is_not_run_twice_but_new_content_is():
    def args(text):
        return {"tool": "reuse_workflow", "args": {"workflow": "群里发消息", "inputs": {"群名": "家庭群", "消息内容": text}}}

    s = Situation(task="给家庭群发一句好，再发一句行", operations=(SEND,),
                  done=("回放工作流「群里发消息」（群名=家庭群，消息内容=好）：做完了",))
    with pytest.raises(Rejected, match="发两次"):
        check(args("好"), s)
    assert check(args("行"), s).tool == "reuse_workflow"


def test_a_workflow_that_keeps_failing_is_not_tried_again():
    failed = "回放工作流「京东搜索商品」失败：找不到"
    s = Situation(task="搜键盘", operations=(SEARCH,), done=(failed, failed))
    with pytest.raises(Rejected, match="失败两次"):
        check({"tool": "reuse_workflow", "args": {"workflow": "京东搜索商品", "inputs": {"商品名": "键盘"}}}, s)


def test_clear_requests_are_not_confirmed_again_but_risky_ones_can_be():
    ask = {"tool": "ask_user", "args": {"question": "请确认要算的算式是 100/8+3 吗？"}}
    with pytest.raises(Rejected, match="不用确认"):
        check(ask, Situation(task="用计算器算 100 除以 8 再加 3"))
    risky = Situation(task="帮我删掉聊天记录")
    assert check({"tool": "ask_user", "args": {"question": "确认要删掉这些吗？"}}, risky).tool == "ask_user"
    assert check({"tool": "ask_user", "args": {"question": "要算什么？"}}, Situation(task="帮我算一下")).tool == "ask_user"


def test_plan_tells_the_model_why_and_asks_again():
    llm = Script({"tool": "reuse_workflow", "args": {"workflow": "不存在"}},
                 {"think": "复用", "tool": "reuse_workflow", "args": {"workflow": "京东搜索商品", "inputs": {"商品名": "键盘"}}})
    d = plan(llm, Situation(task="搜键盘", operations=(SEARCH,)))
    assert d.args["inputs"] == {"商品名": "键盘"}
    assert "不能执行" in llm.asked[1][-1].content


def test_keys_that_quit_or_log_out_are_refused():
    s = Situation(task="x", building="试试")
    for key in ("cmd+q", "Command+Shift+Q", "shift+cmd+q", "ctrl+cmd+q", "cmd+option+esc", "cmd+shift+delete", "alt+f4"):
        with pytest.raises(Rejected):
            check({"tool": "press_key", "args": {"key": key}}, s)
    for key in ("cmd+a", "cmd+s", "Enter", "q", "delete"):
        assert check({"tool": "press_key", "args": {"key": key}}, s).tool == "press_key"


def test_app_switcher_keys_are_refused():
    s = Situation(task="x", building="试试")
    for key in ("cmd+tab", "Command+Tab", "cmd+shift+tab", "alt+tab"):
        with pytest.raises(Rejected, match="borrow"):
            check({"tool": "press_key", "args": {"key": key}}, s)
    assert check({"tool": "press_key", "args": {"key": "tab"}}, s).tool == "press_key"


def test_send_with_no_visible_result_is_not_pressed_again():
    screen = (("e1", "发送"),)
    once = Situation(task="x", building="试试", screen=screen, done=("点击 e1（发送）（画面没有变化）",))
    with pytest.raises(Rejected, match="已经按过了"):  # 看不出结果也不再按：用户选的，宁可让他补一下
        check({"tool": "click", "args": {"target": "e1"}}, once)
    twice = Situation(task="x", building="试试", screen=screen,
                      done=("点击 e1（发送）（画面没有变化）", "按 Enter（画面没有变化）"))
    with pytest.raises(Rejected):
        check({"tool": "click", "args": {"target": "e1"}}, twice)
    with pytest.raises(Rejected):
        check({"tool": "press_key", "args": {"key": "Enter"}}, twice)


def test_sums_are_no_excuse_to_send_made_up_content():
    send = Operation("发消息", "", {"内容": ""}, True)
    args = {"tool": "reuse_workflow", "args": {"workflow": "发消息", "inputs": {"内容": "56088*2"}}}
    with pytest.raises(Rejected, match="to_review"):
        check(args, Situation(task="再乘以 2", operations=(send,), history=(("算", "56088"),)))


def test_saying_it_several_times_never_sends_twice():
    args = {"tool": "reuse_workflow", "args": {"workflow": "群里发消息", "inputs": {"群名": "家庭群", "消息内容": "好"}}}
    s = Situation(task="给家庭群发好，重复 3 次", operations=(SEND,),
                  done=("回放工作流「群里发消息」（群名=家庭群，消息内容=好）：做完了",))
    with pytest.raises(Rejected, match="发两次"):
        check(args, s)


def test_a_rejected_tool_call_is_shown_back_and_asked_again():
    llm = ToolCaller(("route", {"think": "", "to": "果"}), ("fail", {"think": "", "reason": "走不了"}))
    d = plan(llm, BUILDING)
    assert d.tool == "fail" and "用不上" in llm.asked[1][-1].content


def test_clicking_what_did_nothing_twice_is_refused():
    s = Situation(task="点开所有没雷的格子", building="扫雷", screen=(("e5", "1行1列=0"), ("e6", "1行4列未开")),
                  done=("点击 e5（1行1列=0）（画面没有变化）",) * 3)
    with pytest.raises(Rejected, match="已经点了 3 次"):
        check({"tool": "click", "args": {"target": "e5"}}, s)
    assert check({"tool": "click", "args": {"target": "e6"}}, s).tool == "click"
    twice = replace(s, done=s.done[:2])
    assert check({"tool": "click", "args": {"target": "e5"}}, twice).tool == "click"  # 加载慢的按钮多点两回还可以


def test_a_repeat_expands_one_round_into_every_round():
    from cyber_worker.engine.planner import expand_repeat
    one = [{"tool": "click", "args": {"target": "e3"}}, {"tool": "type", "args": {"text": "{n}+{n}"}}]
    out = expand_repeat(one, {"var": "n", "from": 1, "to": 100})
    assert len(out) == 200 and out[1]["args"]["text"] == "1+1" and out[-1]["args"]["text"] == "100+100"
    assert out[0]["args"]["target"] == "e3" and one[1]["args"]["text"] == "{n}+{n}"  # 原来那一轮不被改
    with pytest.raises(Rejected, match="超过"):
        expand_repeat(one, {"from": 1, "to": 100000})
    with pytest.raises(Rejected, match="走不到头"):
        expand_repeat(one, {"from": 5, "to": 1})


def test_an_open_that_failed_is_not_tried_again_as_is():
    s = Situation(task="看看这个网页", done=("打开 https://www.example.com/video/abc 失败：Safari已经开着了",))
    with pytest.raises(Rejected, match="刚才打开失败了"):
        check({"tool": "open", "args": {"target": LINK}}, s)  # 同一个网页，参数不同也算
    assert check({"tool": "open", "args": {"target": "https://www.example.com/other"}}, s).tool == "open"


def test_delete_confirmation_and_option_changes():
    s = Situation(task="把那个视频删了")
    ask = {"question": "确认删除「手冲咖啡」？", "confirm": "视频和分镜一起删"}
    got = check({"tool": "ask_user", "think": "删之前问", "args": ask}, s)
    assert [o["title"] for o in got.args["options"]] == ["删除", "算了"] and got.args["options"][0]["danger"] is True
    which = {"question": "有两个 wsyzym3u8 的视频，删哪个？", "confirm": "挪进回收站"}
    with pytest.raises(Rejected, match="不带 confirm"):   # 还没定下哪个：先列候选让用户挑
        check({"tool": "ask_user", "think": "问删哪个", "args": which}, s)
    options = [{"title": "温和一点", "detail": "不冲你", "changes": ["脾气 −2"]},
               {"title": "活泼一点", "changes": ["活泼 +2", "表情 +1"]}]
    tone = check({"tool": "ask_user", "think": "问往哪边", "args": {"question": "换成哪种语气？", "options": options}}, s)
    assert tone.args["options"][1]["changes"] == ["活泼 +2", "表情 +1"]


def test_the_same_kind_of_show_is_not_given_twice():
    s = Situation(task="都找出来", done=(f"{planner.SHOWN}拼图（卡片接在你的回答后面）",))
    with pytest.raises(Rejected, match="finish"):
        check({"tool": "show", "args": {"kind": "grid", "groups": [{"shots": [3]}]}}, s)
    assert check({"tool": "show", "args": {"kind": "table", "cells": [["1:12", "上山"]]}}, s).tool == "show"  # 换一种可以


def test_saying_it_was_deleted_without_doing_anything_is_refused():
    s = Situation(task="【華語成人AI-短劇】唐羽茉莉花的桃色直播間系列 [結束]删除了")
    with pytest.raises(Rejected, match="没做过的不能说做了"):
        check({"tool": "finish", "think": "用户说删了", "args": {"result": "收到，那个视频已经删了。"}}, s)
    s = Situation(task=s.task, done=("改了：视频「唐羽茉莉花」挪进了回收站",))
    assert check({"tool": "finish", "think": "删好了", "args": {"result": "删了。"}}, s).tool == "finish"


def test_a_delete_confirm_needs_a_full_lookup_first():
    acts = (("video.delete", "删视频", "delete"),)
    ask = {"question": "确认删这两个？", "confirm": "挪进回收站"}
    with pytest.raises(Rejected, match="app_query"):   # 提示里只列了分析过的视频：先查全
        check({"tool": "ask_user", "think": "", "args": ask}, Situation(task="把茉莉花的视频都删了", actions=acts))
    looked = Situation(task="把茉莉花的视频都删了", actions=acts, done=("查 videos：\n- a\n- b",))
    assert check({"tool": "ask_user", "think": "", "args": ask}, looked).tool == "ask_user"


def test_finishing_right_after_a_red_message_is_refused():
    s = Situation(task="搜海贼王", done=("点击 e100（提交验证）（一闪就没了：「请求失败，请重试」（红字））",))
    with pytest.raises(Rejected, match="红字"):
        check({"tool": "finish", "think": "", "args": {"result": "填好了"}}, s)


def test_ask_user_takeover_puts_hand_it_to_me_first():
    s = Situation(task="帮我在示例网站上导出收藏夹")
    d = check({"tool": "ask_user", "args": {"question": "这个网站要先登录，你来？", "takeover": True,
                                            "options": [{"title": "我自己来登录"}, {"title": "换个办法"}]}}, s)
    titles = [o["title"] for o in d.args["options"]]
    assert titles == ["我来操作", "换个办法"]                      # 模型自己写的「我自己来」不重复
    assert d.args["options"][0]["takeover"] is True and d.args["options"][0]["recommend"] is True


def test_ask_user_secrets_adds_tell_me_and_type_takes_only_given_codes():
    s = Situation(task="帮我登录示例网站")
    d = check({"tool": "ask_user", "args": {"question": "要先登录", "takeover": True, "secrets": ["密码", "账号", "别的"],
                                            "options": [{"title": "告诉你账号密码"}, {"title": "换个办法"}]}}, s)
    opts = d.args["options"]
    assert [o["title"] for o in opts] == ["告诉你账号、密码，你来填", "我来操作", "换个办法"]
    assert opts[0]["secrets"] == ["账号", "密码"] and opts[0]["recommend"]
    assert "recommend" not in opts[1] and "secrets" not in d.args
    alone = check({"tool": "ask_user", "args": {"question": "要先登录", "secrets": ["验证码"]}}, s).args["options"]
    assert alone[0]["secrets"] == ["验证码"] and alone[0]["recommend"] is True
    given = replace(s, secrets=(("密码1", "密码，只能在 example.com 上填"),), screen=(("e1", "输入框 密码"),), done=("打开 https://example.com/login",))
    assert check({"tool": "type", "args": {"text": "{密码1}"}}, given).args["text"] == "{密码1}"
    with pytest.raises(Rejected, match="密码2"):
        check({"tool": "type", "args": {"text": "{密码2}"}}, given)
    assert "{密码1}" in describe(given) and "不要说出" in describe(given)


def test_warm_up_sends_the_same_prefix_every_step_starts_with():
    """预热送的是每一步都一样的开头：同一份工具定义、同一段通用提示词；不支持预热的服务什么都不做。"""
    from cyber_worker.engine.planner import warm
    sent = []

    class Server:
        def warm(self, messages, tools, wanted=None, eager=False):
            sent.append((messages, tools))
            return True
    s = Situation(task="", catalog=(("video", "视频", "下载、分析视频", ()),))
    assert warm(Server(), s) and warm(object(), s) is False
    messages, tools = sent[0]
    assert tools == tool_specs(Situation(task="打开微信", catalog=s.catalog))
    stable = messages[0].content.split("## 做事的劲头")[0]  # 通用提示词 + 技能目录：人格之前的都一样
    real = system_prompt(Situation(task="打开微信", catalog=s.catalog, persona="说话简短"))
    assert "技能目录" in stable and real.startswith(stable)


def test_a_question_the_user_already_answered_is_not_asked_again_in_other_words():
    """问过、用户也答了：换个说法再问会被退回，叫它照答案做；别的问题照问。"""
    asked = ("问了用户「右上角有两个图标：一个是放大镜（搜索），另一个看不清是什么。你说的是齿轮那个，是哪一个？」，"
             "用户回答：放大镜旁边那个")
    s = Situation(task="点右上角的齿轮", done=(asked,))
    for again in ("右上角有两个图标：一个是放大镜，另一个是放大镜旁边那个看不清的。你要点哪个？",
                  "右上角有两个图标，再确认一下你要点哪个？"):
        with pytest.raises(Rejected, match="放大镜旁边那个"):
            check({"tool": "ask_user", "args": {"question": again}}, s)
    assert check({"tool": "ask_user", "args": {"question": "点完以后要不要顺便把声音关掉？"}}, s).tool == "ask_user"


def test_a_long_piece_may_contain_the_words_deleted_or_sent():
    task = "你来当判官，写一份搞笑的判决书：他说好六点来接我，七点半才到。"
    verdict = "被告全责。" * 60 + "「随便」两个字从你词典里删了。"
    assert check({"tool": "finish", "think": "写好了", "args": {"result": verdict}}, Situation(task=task)).tool == "finish"
    with pytest.raises(Rejected, match="没做过的不能说做了"):  # 真是要它删的：写得再长也要先做
        check({"tool": "finish", "think": "删了", "args": {"result": verdict}}, Situation(task="把判决书删掉"))


def test_saying_it_was_recorded_needs_something_recorded():
    """用户要把总结记下来：没记就说「全记好了」退回；卡片照给，只是回答先不收。"""
    import pytest

    from cyber_worker.engine.planner import Rejected, Situation, check
    s = Situation(task="总结成几个套路，一条条记成写作套路", done=("从头读到尾",))
    done = {"tool": "finish", "think": "x", "args": {"result": "6 个套路全记好了。"}}
    with pytest.raises(Rejected, match="一条都没有真的记"):
        check(done, s)
    card = {"tool": "show", "think": "x", "args": {"kind": "blocks", "blocks": [{"type": "text", "text": "套路一"}],
                                                   "answer": "全记好了"}}
    assert "answer" not in check(card, s).args
    saved = Situation(task=s.task, done=("改了：记住了：套路一",))
    assert check(done, saved).tool == "finish" and check(card, saved).args["answer"] == "全记好了"
    plain = Situation(task="看看他昨天说了什么", done=("读了",))
    assert check({**done, "args": {"result": "他说作业都记下了"}}, plain).tool == "finish"  # 说的是别人，用户也没要记
