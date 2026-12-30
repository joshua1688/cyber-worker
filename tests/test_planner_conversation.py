"""一件事里问模型的消息只往后追加：后一问 = 前一问原样 + 新的（本地模型服务只有这样才用得上缓存）。"""

import datetime
from dataclasses import replace

from planner_fakes import Script

from cyber_worker.engine.planner import Conversation, Situation, plan

NOW = datetime.datetime(2026, 11, 27, 9, 30)
S1 = Situation(task="看第 3 条", now=NOW, screen=(("e1", "第 1 条"), ("e2", "第 2 条")))


def _next(s: Situation, **more) -> Situation:
    return replace(s, **more)


def test_later_steps_only_append():
    c = Conversation()
    first = c.prompt(S1)
    c.answered({"tool": "scroll", "think": "往下翻", "args": {"direction": "down"}})
    s2 = _next(S1, done=("滚动 往下",), screen=(("e3", "第 3 条"),),
               skills=("【网页】大类",), allowed_tools=("grid",))
    second = c.prompt(s2)
    assert second[:len(first)] == first
    call, result = second[len(first)], second[len(first) + 1]
    assert call.tool_call == ("scroll", {"think": "往下翻", "direction": "down"})
    assert result.role == "tool" and result.call_id == call.call_id
    assert "刚做的：滚动 往下" in result.content and "[e3] 第 3 条" in result.content
    assert "【网页】大类" in result.content and "`grid`" in result.content  # 后加的技能追加在后面
    assert "【网页】大类" not in second[0].content  # 系统提示不变


def test_asking_again_without_news_resends_the_same():
    c = Conversation()
    first = c.prompt(S1)
    assert c.prompt(S1) == first


def test_a_new_task_or_too_long_starts_over():
    c = Conversation()
    c.prompt(S1)
    c.answered({"tool": "scroll", "args": {}})
    assert len(c.prompt(Situation(task="别的事", now=NOW))) == 2
    small = Conversation(budget=10)
    small.prompt(S1)
    small.answered({"tool": "scroll", "args": {}})
    then = _next(S1, done=("滚动 往下",))
    small.prompt(then)
    small.answered({"tool": "scroll", "args": {}})
    assert len(small.prompt(_next(then, done=(*then.done, "滚动 往下")))) == 2  # 余地也用完了


def test_a_long_first_message_still_leaves_room_to_go_on():
    """头一条自己就到上限（看过的内容多）：从头发一次以后接着往后加，不能每一步都整段重读。"""
    c = Conversation(budget=4000)
    s = replace(S1, viewed=("看过的" * 1500,))
    c.prompt(s)
    sizes = []
    for i in range(4):
        c.answered({"tool": "scroll", "args": {}})
        s = _next(s, done=(*s.done, f"滚动 往下 {i}"))
        sizes.append(len(c.prompt(s)))
    assert sizes[:3] == [4, 6, 8]


def test_remembering_something_midway_does_not_resend_everything():
    c = Conversation()
    first = c.prompt(S1)
    c.answered({"tool": "scroll", "args": {}})
    again = c.prompt(_next(S1, done=("滚动 往下",), memory=("用户会骑车。",)))
    assert again[:2] == first and len(again) == 4
    c.answered({"tool": "finish", "args": {}})
    assert "用户会骑车" in c.prompt(Situation(task="别的事", now=NOW, memory=("用户会骑车。",)))[0].content


def test_old_long_answers_are_shortened_but_the_last_one_is_whole():
    from cyber_worker.engine.planner.prompt import recent_history
    letter = "开头" + "字" * 5000 + "结尾"
    got = recent_history([("写封信", letter), ("短的", "好"), ("再写一封", letter)])
    assert len(got[0][1]) < 1400 and got[0][1].startswith("开头") and got[0][1].endswith("结尾") and "省了" in got[0][1]
    assert got[1] == ("短的", "好") and got[2][1] == letter


def test_the_middle_of_an_old_answer_can_be_fetched_back():
    """长计划 → 闲聊两句 → 要改中间那天：省掉的那段写明怎么取，照着取得回来。"""
    import re

    from cyber_worker.engine.planner.compact import ResultStore
    from cyber_worker.engine.planner.prompt import recent_history
    plan = "\n".join(f"第 {i} 天：" + f"早饭{i}号餐，" * 60 for i in range(1, 8))
    talk = [("排 7 天的饭", plan), ("今天好冷", "多穿点"), ("嗯", "嗯")]
    store = ResultStore()
    told = recent_history(talk, store.keep)[0][1]
    assert "第 4 天" not in told
    n = re.search(r"`id`: (\d+)", told)
    assert n and "第 4 天：早饭4号餐" in store.page(int(n[1]))
    assert recent_history(talk, store.keep)[0][1] == told and len(store.texts) == 1  # 每一问写的都一样，缓存照样命中


def test_a_tracking_link_of_thousands_of_characters_is_not_listed():
    from cyber_worker.automation.agent.tools.web import told_link
    assert told_link("https://a.example/video/BV1?utm_source=x") == "https://a.example/video/BV1"
    assert "http" not in told_link("https://ad.example/sync?msg=" + "a%7C" * 900)


def test_refused_answers_stay_in_the_history():
    c = Conversation()
    llm = Script({"tool": "click", "args": {"target": "e9"}, "think": "点"},
                 {"tool": "fail", "args": {"reason": "没有第 3 条"}, "think": "没有"})
    s = replace(S1, building="看帖子")
    d = plan(llm, s, convo=c)
    assert d is not None and d.tool == "fail"
    roles = [m.role for m in c.messages]
    assert roles == ["system", "user", "assistant", "tool", "assistant"]
    assert "不能执行" in c.messages[3].content
    assert llm.asked[1][:4] == c.messages[:4]  # 第二问就是第一问加上被退回的那次


def test_the_app_action_index_is_in_the_fixed_part_and_sent_once():
    """软件操作清单每件事都一样：放在固定不变的开头（缓存命中），清单更新时不跟着重发。"""
    actions = tuple((f"video.act{i}", f"操作{i}", "change", {}) for i in range(20))
    c = Conversation()
    s = replace(S1, actions=actions, persona="话少")
    first = c.prompt(s)
    head = first[0].content
    assert "video.act7" in head and head.index("video.act7") < head.index("话少") and "video.act7" not in first[1].content
    c.answered({"tool": "web_list", "args": {}})
    assert "video.act7" not in c.prompt(_next(s, lists=("清单 1「热门」：",)))[-1].content


def test_a_skill_tool_is_recorded_the_way_it_is_called():
    """工具定义里只有 skill_tool 这个入口：历史里写成直接调，模型会照着调一个定义里没有的名字。"""
    c = Conversation()
    c.prompt(S1)
    c.answered({"tool": "grid", "think": "看格子", "args": {"find": ["头"]}})
    assert c.messages[-1].tool_call == ("skill_tool", {"think": "看格子", "tool": "grid", "args": {"find": ["头"]}})


def test_a_new_errand_keeps_only_the_start_of_old_answers():
    from cyber_worker.engine.planner.prompt import recent_history
    kept: list[str] = []
    long = "头" + "字" * 900 + "尾"
    talk = [("写封信", long), ("短的", "好"), ("再写一封", long)]
    got = recent_history(talk, lambda t: kept.append(t) or len(kept), alone=True)
    assert all(len(a) < 400 for _, a in got) and got[1][1] == "好"
    assert got[2][1].startswith("头") and got[2][1].endswith("尾") and "read_result" in got[2][1]
