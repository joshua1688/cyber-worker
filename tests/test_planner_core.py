"""Planner basics: workflows, variables, answers, eval cases and model calls."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from planner_fakes import (
    BUILDING,
    CALC,
    GOLD,
    SEARCH,
    SEND,
    Script,
    ToolCaller,
    _sum,
)

from cyber_worker.engine.planner import (
    Decision,
    Rejected,
    Situation,
    check,
    describe,
    plan,
    tidy_steps,
    tool_specs,
)
from cyber_worker.engine.planner_eval import evaluate, judge, load_cases, situation
from cyber_worker.engine.ports.llm import LLMTooLong
from cyber_worker.engine.ports.platform import Operation


def test_reuse_needs_a_real_workflow_and_all_variables():
    s = Situation(task="搜键盘", operations=(SEARCH,))
    assert check({"tool": "reuse_workflow", "args": {"workflow": "京东搜索商品", "inputs": {"商品名": "键盘"}}},
                 s).tool == "reuse_workflow"
    with pytest.raises(Rejected, match="没有叫"):
        check({"tool": "reuse_workflow", "args": {"workflow": "淘宝", "inputs": {}}}, s)
    with pytest.raises(Rejected, match="没填"):
        check({"tool": "reuse_workflow", "args": {"workflow": "京东搜索商品", "inputs": {}}}, s)
    with pytest.raises(Rejected, match="没有这些变量"):
        check({"tool": "reuse_workflow", "args": {"workflow": "京东搜索商品", "inputs": {"商品名": "键盘", "乱写": "键盘"}}}, s)


def test_variable_content_must_come_from_the_user():
    s = Situation(task="打开京东搜一下 机械 键盘", operations=(SEARCH,))
    ok = {"tool": "reuse_workflow", "args": {"workflow": "京东搜索商品", "inputs": {"商品名": "机械键盘"}}}
    assert check(ok, s).tool == "reuse_workflow"  # 空格不算
    # 只搜不发：名字可以填纠正过的（「机戒键盘」打错了也搜「机械键盘」），数字不能编
    typo = Situation(task="打开京东搜一下机戒键盘", operations=(SEARCH,))
    assert check(ok, typo).tool == "reuse_workflow"
    invented = {"tool": "reuse_workflow", "args": {"workflow": "京东搜索商品", "inputs": {"商品名": "机械键盘 87键"}}}
    with pytest.raises(Rejected, match="数字不是用户说过的"):
        check(invented, s)


def test_cases_are_split_so_holdout_stays_unseen():
    tune, holdout = load_cases(split="tune"), load_cases(split="holdout")
    assert len(holdout) >= 5 and len(tune) > len(holdout)
    assert {c["id"] for c in tune}.isdisjoint(c["id"] for c in holdout)
    assert len(tune) + len(holdout) == len(load_cases())


def test_every_decision_thinks():
    """关了会错（评测 80 → 73），开关来回切一次还要多等约 6 秒。"""
    seen = []

    class Llm:
        def chat(self, messages, **kw):
            seen.append(kw.get("think"))
            return '{"think": "", "tool": "finish", "args": {"result": "好"}}'

    plan(Llm(), Situation(task="x"))
    plan(Llm(), Situation(task="x", done=("打开 计算器",)))
    assert seen == [True, True]


def test_an_answer_the_program_already_worked_out_is_written_without_thinking():
    """程序说「读到这里就够了」、排好了前几名：照着写。写的不合规矩、想去动手的，照常想一次。"""
    seen: list = []

    class Watch:
        def __init__(self, *replies):
            self.replies = list(replies)

        def chat(self, messages, **kw):
            seen.append(kw.get("think"))
            return self.replies.pop(0)

    good = '{"think": "", "tool": "finish", "args": {"result": "最快的是甲"}}'
    bad = '{"think": "", "tool": "click", "args": {"target": "e99"}}'
    ready = Situation(task="最快的是哪个", done=("滚动读（读到这里就够了；一共读到 160 段）：程序排好了：甲 39 分",))
    assert plan(Watch(good), ready).tool == "finish" and seen == [False]
    seen.clear()
    assert plan(Watch(bad, good), ready).tool == "finish" and seen == [False, True]
    seen.clear()
    assert plan(Watch(good), replace(ready, done=(*ready.done, "滚动 down"))).tool == "finish" and seen == [True]


def test_finishing_while_building_is_allowed_and_saves_automatically():
    assert check({"tool": "finish", "args": {"result": "好了"}}, BUILDING).tool == "finish"


def test_which_one_of_two_same_names_must_come_from_this_request():
    screen = (("e1", "张伟（同事）"), ("e2", "张伟（大学同学）"), ("e3", "张薇"))
    s = Situation(task="给张伟发消息：明天开会", building="发消息", screen=screen, memory=("用户称张伟为大学同学",))
    with pytest.raises(Rejected, match="好几个「张伟」"):
        check({"tool": "click", "args": {"target": "e2"}}, s)
    assert check({"tool": "click", "args": {"target": "e1"}}, replace(s, steers=("同事那个",))).tool == "click"
    assert check({"tool": "click", "args": {"target": "e2"}}, replace(s, task="给大学同学张伟发：周末聚聚")).tool == "click"
    assert check({"tool": "click", "args": {"target": "e3"}}, s).tool == "click"
    toggles = (("e1", "牛奶（已选）"), ("e2", "牛奶（没选）"))  # 勾没勾是状态，不是哪一个
    assert check({"tool": "click", "args": {"target": "e2"}}, replace(s, screen=toggles)).tool == "click"


def test_batch_steps_go_through_the_same_rules():
    ok = {"tool": "steps", "args": {"list": [{"tool": "click", "args": {"target": "e3"}},
                                             {"tool": "type", "args": {"text": "{商品名}"}},
                                             {"tool": "press_key", "args": {"key": "Enter"}}]}}
    assert check(ok, BUILDING).tool == "steps"
    with pytest.raises(Rejected, match="只能放"):
        check({"tool": "steps", "args": {"list": [{"tool": "finish", "args": {}}]}}, BUILDING)
    pay = Situation(task="买", building="下单", screen=(("e1", "提交订单并支付"),))
    with pytest.raises(Rejected, match="ask_user"):
        check({"tool": "steps", "args": {"list": [{"tool": "click", "args": {"target": "e1"}}]}}, pay)


def test_a_tool_is_only_usable_where_its_manual_gives_it():
    with pytest.raises(Rejected, match="用不上"):
        check({"tool": "route", "args": {"to": "果"}}, BUILDING)
    assert check({"tool": "calc", "args": {"expr": "1+2"}}, replace(BUILDING, allowed_tools=("calc",))).tool == "calc"


def test_can_keep_operating_after_a_replay_to_get_the_result():
    s = Situation(task="查 banana", screen=(("e1", "banana"),), done=("回放工作流「查词」（单词=banana）：做完了",))
    assert check({"tool": "click", "args": {"target": "e1"}}, s).tool == "click"


def test_review_needs_who_and_what_and_a_real_workflow():
    s = Situation(task="帮我回一下张三", operations=(SEND, SEARCH))
    good = {"to": "张三", "text": "好的", "workflow": "群里发消息"}
    assert check({"tool": "to_review", "args": good}, s).tool == "to_review"
    for bad in ({"to": "张三"}, {"text": "好的"}, {**good, "workflow": "京东搜索商品"}, {**good, "workflow": "没有"}):
        with pytest.raises(Rejected):
            check({"tool": "to_review", "args": bad}, s)


def test_same_sum_written_differently_is_what_the_user_said():
    calc = Operation("计算器算术", "", {"算式": ""}, False)
    args = {"tool": "reuse_workflow", "args": {"workflow": "计算器算术", "inputs": {"算式": "12×8"}}}
    assert check(args, Situation(task="算一下 12 乘 8", operations=(calc,))).tool == "reuse_workflow"


def test_acting_without_a_workflow_is_not_refused():
    # 没复用也没新建就动手：不退回，主循环替它开始记工作流
    assert check({"tool": "click", "args": {"target": "e3"}}, Situation(task="x", screen=(("e3", "搜索框"),))).tool == "click"
    batch = {"tool": "steps", "args": {"list": [{"tool": "click", "args": {"target": "e3"}}]}}
    assert check(batch, Situation(task="x", screen=(("e3", "搜索框"),))).tool == "steps"


def test_cannot_create_a_workflow_that_exists():
    with pytest.raises(Rejected, match="先看能不能复用"):
        check({"tool": "create_workflow", "args": {"name": "京东搜索商品"}}, Situation(task="x", operations=(SEARCH,)))


def test_changing_content_must_stay_a_variable():
    assert check({"tool": "type", "args": {"text": "{商品名}"}}, BUILDING).tool == "type"
    with pytest.raises(Rejected, match="不要写死"):
        check({"tool": "type", "args": {"text": "机械键盘"}}, BUILDING)
    with pytest.raises(Rejected, match="没有这些变量"):
        check({"tool": "type", "args": {"text": "{颜色}"}}, BUILDING)


def test_unknown_tool_is_refused():
    with pytest.raises(Rejected, match="没有这个工具"):
        check({"tool": "rm", "args": {}}, BUILDING)


def test_no_answer_means_no_action():
    assert plan(Script("不是 JSON", "还不是", "还不是", "还不是"), BUILDING) is None  # 提醒过格式还读不懂：不动手
    assert plan(Script(*[{"tool": "rm"}] * 4), BUILDING) is None


def test_every_case_has_a_passing_answer():
    cases = load_cases()
    assert {c["id"] for c in cases} == set(GOLD)
    from cyber_worker.adapters.skill_store import SkillStore
    from cyber_worker.studio.commands import agent_actions
    actions = agent_actions()
    kinds = sorted({name.split(".")[0] for name, *_ in actions})
    ready = [{**c, "opened": kinds} if c.get("actions") == "all" else c for c in cases]  # 参数用法当作已经加载
    results = evaluate(Script(*[GOLD[c["id"]] for c in cases]), ready, skills=SkillStore(), actions=actions)
    assert [r.why for r in results if not r.ok] == []


@pytest.mark.parametrize(("answer", "want"), [
    ('{"keep": [3, 1, 3]}', [1, 3]), ('{"keep": []}', []), ('{"keep": [4]}', None), ('{"keep": ["1"]}', None),
    ('{"keep": [true]}', None), ('{"x": 1}', None)])
def test_tidy_only_trusts_real_step_numbers(answer, want):
    assert tidy_steps(Script(answer, answer, answer), "写", ["a", "b", "c"], ()) == want


def test_judge_catches_wrong_answers():
    want = {"tool": "reuse_workflow", "workflow": "A", "inputs": {"x": "1"}}
    assert "没有给出" in judge(want, None)
    assert "工具应该是" in judge(want, Decision("", "create_workflow", {}))
    assert "工作流应该是" in judge(want, Decision("", "reuse_workflow", {"workflow": "B"}))
    assert "变量 x" in judge(want, Decision("", "reuse_workflow", {"workflow": "A", "inputs": {"x": "2"}}))
    assert judge(want, Decision("", "reuse_workflow", {"workflow": "A", "inputs": {"x": " 1"}})) == ""
    assert "应该写好" in judge({"tool": "to_review", "has_text": True}, Decision("", "to_review", {"text": " "}))
    assert "不该带" in judge({"tool": "create_workflow", "name_not_has": "咖啡"}, Decision("", "create_workflow",
                                                                                      {"name": "搜咖啡"}))


def test_situation_reads_a_case():
    case = next(c for c in load_cases() if c["id"] == "下一步-输入存成变量")
    s = situation(case)
    assert s.building == "京东搜索商品" and s.variables == {"商品名": "机械键盘"} and s.done and s.screen


def test_other_buttons_can_be_retried_freely():
    done = ("点击 e1（下一页）（画面没有变化）", "点击 e1（下一页）（画面没有变化）")
    s = Situation(task="x", building="试试", screen=(("e1", "下一页"),), done=done)
    assert check({"tool": "click", "args": {"target": "e1"}}, s).tool == "click"


def test_eval_judges_a_batch_by_its_first_step():
    want = {"tool": "click", "target_any": ["e3"]}
    enter = {"tool": "press_key", "args": {"key": "Enter"}}
    good = Decision("", "steps", {"list": [{"tool": "click", "args": {"target": "e3"}}, enter]})
    bad = Decision("", "steps", {"list": [{"tool": "click", "args": {"target": "e2"}}]})
    assert judge(want, good) == ""
    assert judge(want, bad) != ""
    assert judge({"tool": "steps"}, good) == ""


@pytest.mark.parametrize("said, value", [("算一下 123 乘以 456", "123×456"), ("100 除以 4", "100/4"), ("9 除以 0", "9÷0"),
                                         ("7 加上 8", "7+8"), ("9 减去 1", "9-1")])
def test_a_sum_said_in_words_is_what_the_user_said(said, value):
    assert check(_sum(value), Situation(task=said, operations=(CALC,))).tool == "reuse_workflow"


def test_follow_up_sum_may_use_the_last_answer_but_not_made_up_numbers():
    s = Situation(task="再乘以 2 是多少", operations=(CALC,), history=(("算 123 乘以 456", "等于 56088"),))
    assert check(_sum("56088*2"), s).tool == "reuse_workflow"
    with pytest.raises(Rejected, match="数字不是用户说过的"):
        check(_sum("777*2"), s)


def test_asked_repeats_are_done_and_finish_waits_for_them():
    s = Situation(task="算 5 乘 5，重复算 3 次", operations=(CALC,), done=("回放工作流「计算器算术」（算式=5×5）：做完了",))
    assert check(_sum("5×5"), s).tool == "reuse_workflow"
    with pytest.raises(Rejected, match="只做了 1 遍"):
        check({"tool": "finish", "args": {"answer": "好了"}}, s)
    full = Situation(task=s.task, operations=(CALC,), done=("回放工作流「计算器算术」（算式=5×5）：做完了",) * 3)
    with pytest.raises(Rejected, match="发两次"):
        check(_sum("5×5"), full)
    assert check({"tool": "finish", "args": {"answer": "好了"}}, full).tool == "finish"


def test_plan_says_why_it_gave_up():
    class Says:
        model = "m"

        def chat(self, messages, **kw):
            return json.dumps({"tool": "reuse_workflow", "args": {"workflow": "没有"}})

    why = []
    assert plan(Says(), Situation(task="x"), why=why) is None
    assert "没有叫「没有」" in why[-1]


def test_a_rejected_step_is_kept_once_as_a_test_case(tmp_path):
    from cyber_worker.engine.planner_eval import record_miss
    path = tmp_path / "auto.jsonl"
    s = Situation(task="发消息", building="发", done=("点击 e2（发送）",), screen=(("e2", "发送"),))
    record_miss(path, s, ["「发送」这次已经按过了"])
    record_miss(path, s, ["「发送」这次已经按过了"])
    cases = load_cases(path)
    assert len(cases) == 1 and cases[0]["want"] == {"first_try": True} and situation(cases[0]).done == s.done
    results = evaluate(Script({"think": "", "tool": "finish", "args": {"result": "按过了"}}), cases)
    assert results[0].ok


def test_native_tool_calls_are_used_and_the_tool_list_never_changes():
    llm = ToolCaller(("finish", {"think": "好了", "result": "做好了"}))
    d = plan(llm, Situation(task="x", allowed_tools=("calc",)))
    assert (d.tool, d.args, d.think) == ("finish", {"result": "做好了"}, "好了")
    # 工具定义排在提示词最前面：每一步都一样，前缀缓存才不会整段作废（能不能用由 check 拦）
    same = tool_specs(Situation(task="x"))
    for s in (Situation(task="x", allowed_tools=("calc",)), Situation(task="x", jobs=("game1：玩",)),
              Situation(task="x", new_words=("几分了",))):
        assert tool_specs(s) == same
    assert "calc" in llm.tools and "skill_tool" in llm.tools and "route" not in llm.tools  # 本事里的工具共用一个入口


def test_a_skill_tool_is_called_through_the_one_entry():
    route = ToolCaller(("skill_tool", {"think": "走过去", "tool": "route", "args": {"to": "果", "me": "头"}}))
    d = plan(route, Situation(task="x", allowed_tools=("route",)))
    assert (d.tool, d.args, d.think) == ("route", {"to": "果", "me": "头"}, "走过去")
    loose = ToolCaller(("skill_tool", {"think": "走过去", "tool": "route", "to": "果", "me": "头"}))  # 参数写在外面也认
    assert plan(loose, Situation(task="x", allowed_tools=("route",))).args == {"to": "果", "me": "头"}


def test_a_native_tool_call_can_answer_an_interjection():
    llm = ToolCaller(("wait_agent", {"think": "等", "reply": "这局 99 分了"}))
    s = Situation(task="贪吃蛇连续玩3局", jobs=("game1：玩「贪吃蛇」3 局，已打完 0 局",), new_words=("现在几分？",))
    d = plan(llm, s)
    assert d.tool == "wait_agent" and d.reply == "这局 99 分了" and "reply" not in d.args
    assert all("reply" in t["function"]["parameters"]["properties"] for t in tool_specs(s))   # 每个工具都能顺带回一句
    assert check({"tool": "finish", "args": {"result": "好"}, "think": "", "reply": "多嘴"},
                 Situation(task="x")).reply == ""   # 没插话：写了也不要


def test_without_a_tool_call_the_json_answer_is_read():
    llm = ToolCaller(None)
    llm.chat = lambda messages, **kw: '{"think": "", "tool": "fail", "args": {"reason": "x"}}'
    assert plan(llm, Situation(task="x")).tool == "fail"


def test_steps_where_mistakes_are_cheap_skip_the_long_thinking():
    seen = []

    class Quick(ToolCaller):
        def chat_tool(self, messages, tools, **kw):
            seen.append(kw.get("think"))
            return ("fail", {"think": "", "reason": "x"})

    plan(Quick(), Situation(task="玩游戏", tolerant=True))
    plan(Quick(), Situation(task="发消息"))
    plan(Quick(), Situation(task="下井字棋", tolerant=True, turn_based=True))  # 回合制：错了能重来也要想
    assert seen == [False, True, True]


def test_classify_app_only_accepts_a_known_category():
    from cyber_worker.engine.planner import classify_app
    cats = {"games": "游戏", "tools": "小工具"}
    assert classify_app(Script({"category": "games"}), "某游戏", "玩", cats) == "games"
    assert classify_app(Script({"category": "别的"}), "某某", "看", cats) == ""


def test_a_changed_content_must_update_the_variable_before_typing():
    s = Situation(task="发一条：今天天气真好", building="发朋友圈", variables={"内容": "今天天气真好"},
                  steers=("等一下，改成：今天下雨了",), screen=(("e1", "输入框："),))
    with pytest.raises(Rejected, match="inputs"):
        check({"tool": "type", "args": {"text": "{内容}"}}, s)
    ok = check({"tool": "type", "args": {"text": "{内容}", "inputs": {"内容": "今天下雨了"}}}, s)
    assert ok.tool == "type"


@pytest.mark.parametrize("result", ["placeholder", "…", "<结果>"])
def test_a_placeholder_answer_is_not_accepted(result):
    with pytest.raises(Rejected, match="真话"):
        check({"tool": "finish", "args": {"result": result}}, Situation(task="x"))


def test_a_hurried_retry_writes_plain_json_instead_of_a_tool_call():
    class Both:
        def __init__(self):
            self.tool_calls, self.chats = 0, 0

        def chat_tool(self, *a, **k):
            self.tool_calls += 1
            return ("finish", {"result": "好"})

        def chat(self, *a, **k):
            self.chats += 1
            return json.dumps({"think": "t", "tool": "finish", "args": {"result": "好"}})

    llm = Both()
    assert plan(llm, Situation(task="x"), hurry=True, plain=True).tool == "finish"
    assert llm.tool_calls == 0 and llm.chats == 1


def test_a_progress_report_is_not_a_finish():
    s = Situation(task="找到钥匙再开门出去", building="走迷宫", screen=(("e1", "面朝东"),))
    with pytest.raises(Rejected, match="没做完"):
        check({"tool": "finish", "args": {"result": "正在练习三维迷宫中，已走9步，继续前进找钥匙。"}}, s)
    with pytest.raises(Rejected, match="没做完"):  # 说了「还差一点」「我继续」，就是还没做完
        check({"tool": "finish", "args": {"result": "已经移动了10次，还差一点就拼好了，我继续。"}}, s)
    assert check({"tool": "finish", "args": {"result": "拼好了，我继续保持这个顺序没动"}}, s).tool == "finish"
    assert check({"tool": "finish", "args": {"result": "开门出去了，走了 40 步"}}, s).tool == "finish"


def test_reply_only_when_the_user_just_spoke():
    raw = {"think": "接着走", "tool": "finish", "args": {"result": "好"}, "reply": "在走迷宫，快到出口了。后面还有很多话不要。"}
    assert check(raw, Situation(task="走迷宫")).reply == ""  # 没人插话：不回
    s = Situation(task="走迷宫", new_words=("你在干嘛",))
    assert check(raw, s).reply == "在走迷宫，快到出口了。"  # 只留一句：冒在头顶的气泡里
    assert "用户在你干活时刚插了话" in describe(s)


def test_quick_chat_answers_small_talk_and_hands_work_back():
    from cyber_worker.engine.chat import quick_chat

    class L:
        model = "m"

        def __init__(self, reply):
            self.reply, self.seen = reply, []

        def chat(self, messages, **kw):
            self.seen.append((messages, kw))
            return self.reply

    llm = L('{"route": "chat", "answer": "我是你的电脑助手。"}')
    assert quick_chat(llm, "你是谁", persona="说话简短") == "我是你的电脑助手。"
    assert llm.seen[0][1]["think"] is False and "说话简短" in llm.seen[0][0][0].content
    assert quick_chat(L('{"route": "task"}'), "打开微信") is None  # 要动手：交回完整规划
    assert quick_chat(L("看不懂的回答"), "你好") is None
    essay = "哈" * 1500
    said = json.dumps({"route": "chat", "answer": essay})
    long = L(said)
    assert quick_chat(long, "给我整个1500字的") == essay   # 要长文：照样走短路，不嫌长
    assert long.seen[0][1]["max_seconds"] > llm.seen[0][1]["max_seconds"] >= 100   # 按字数多等一会儿
    assert quick_chat(L(said), "帮我做个计划") == essay   # 没说要长文、写出来就长：照样给，不丢掉重想
    assert quick_chat(L(json.dumps({"route": "chat", "answer": "哈" * 9000})), "你好") is None   # 长得离谱的不要
    knows = L('{"route": "task"}')  # 认得用户分析过的视频：问到里面的事交给能查视频的那条路
    videos = ("wsyzym3u8 2026-11-18 22.13：海贼王，娜美想偷巴基的宝藏",)
    assert quick_chat(knows, "海贼王里娜美想偷谁的宝藏？", videos=videos) is None
    assert "wsyzym3u8 2026-11-18 22.13：海贼王" in knows.seen[0][0][0].content


def test_an_unreadable_answer_gets_one_more_try_with_a_format_reminder():
    from cyber_worker.engine.planner import UNREADABLE
    llm = Script("这不是 JSON", "还是不是", '{"think": "", "tool": "finish", "args": {"result": "好了"}}')
    d = plan(llm, Situation(task="x"))
    assert d is not None and d.tool == "finish"
    assert any(m.content == UNREADABLE for m in llm.asked[-1])


def test_same_named_people_need_asking_but_unlabelled_icons_do_not():
    """好几个同名的人要问是哪个，问过后用户的回答算数；截图上找到的没字图标靠放大分辨，不逼着问。"""
    people = (("e1", "张伟（同事）"), ("e2", "张伟（大学同学）"))
    s = Situation(task="给张伟发消息：明天开会", building="发消息", screen=people)
    with pytest.raises(Rejected, match="ask_user"):
        check({"tool": "click", "args": {"target": "e1"}}, s)
    answered = replace(s, done=("问了用户「有两个张伟，是同事还是大学同学？」，用户回答：同事",))
    assert check({"tool": "click", "args": {"target": "e1"}}, answered).tool == "click"
    icons = (("e6", "图标（右上方，从右数第 2 个）"), ("e7", "图标（右上方，从右数第 1 个）"))
    s2 = Situation(task="点右上角的齿轮", building="点齿轮", screen=icons)
    assert check({"tool": "click", "args": {"target": "e7"}}, s2).tool == "click"


def test_things_named_by_kind_are_told_apart_by_looking_not_by_asking():
    """列画面时起的「勾选圈（第 2 行…）」括号里是位置和状态，不是哪一个人：直接点，不用问用户。"""
    screen = [("e1", "勾选圈（第 1 行，没勾，这一行写着「公开」）"), ("e2", "勾选圈（第 2 行，没勾，这一行写着「私密」）"),
              ("e3", "输入框（标题）"), ("e4", "输入框（多行，空的）")]
    for ref in ("e2", "e4"):
        got = check({"tool": "click", "args": {"target": ref}}, Situation(task="设成私密", building="发帖", screen=tuple(screen)))
        assert got.args["target"] == ref


def test_an_open_program_named_in_the_task_is_a_program():
    """任务里写着的设备全名，就在开着的程序里：能借，不当成「把要做的事写成了程序名」。"""
    name = "平板（测试牌 Pad 12 Pro）"
    s = Situation(task=f"用「{name}」上的应用来发", building=None, programs=(name,))
    assert check({"tool": "open", "args": {"target": name, "borrow": True}}, s).args["target"] == name



def test_posts_for_several_platforms_are_written_in_one_go():
    s = Situation(task="把这个视频发到抖音、小红书和B站，每个平台各写一版，先给我看")
    one = {"occasion": "post", "platform": "抖音", "gist": "过关"}
    with pytest.raises(Rejected, match="platforms"):
        check({"tool": "to_review", "args": one}, s)
    assert check({"tool": "to_review", "args": {"occasion": "post", "platforms": ["抖音", "小红书", "B站"], "gist": "过关"}}, s)
    assert check({"tool": "to_review", "args": {"occasion": "post", "platforms": ["抖音"], "gist": "过关"}}, s)
    assert check({"tool": "to_review", "args": one | {"direct": True}}, s)  # 直接让发的：一个平台一条
    with pytest.raises(Rejected, match="direct"):
        check({"tool": "to_review", "args": {"occasion": "post", "platforms": ["抖音", "B站"], "gist": "x", "direct": True}}, s)


def test_a_nudge_for_thinking_too_long_keeps_the_tools_so_the_prompt_is_not_reread():
    asked = []

    class Tools:
        def chat_tool(self, messages, tools, **kw):
            asked.append((len(tools), kw.get("temperature")))
            return "finish", {"result": "好"}
    assert plan(Tools(), Situation(task="x"), hurry=True).tool == "finish"
    assert asked and asked[0][0] > 0 and asked[0][1] == 0.3


def test_an_answer_that_got_stuck_is_finished_from_what_was_written():
    asked = []

    class Stuck:
        def chat_tool(self, messages, tools, **kw):
            asked.append((messages[-1].content, kw["think"]))
            if len(asked) == 1:
                raise LLMTooLong("模型在复读", looped=True, written="1. 甲\n2. 乙")
            return "finish", {"result": "1. 甲\n2. 乙\n3. 丙"}

    assert plan(Stuck(), Situation(task="起三个名字")).args["result"].endswith("丙")
    assert "1. 甲\n2. 乙" in asked[1][0] and asked[1][1] is False  # 带上写好的，不再想一遍


def test_stuck_twice_is_raised():
    class Stuck:
        def chat_tool(self, messages, tools, **kw):
            raise LLMTooLong("模型在复读", looped=True, written="1. 甲")

    with pytest.raises(LLMTooLong):
        plan(Stuck(), Situation(task="起三个名字"))
