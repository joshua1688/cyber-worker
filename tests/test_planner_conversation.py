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
               skills=("【网页】大类",), allowed_tools=("calc",))
    second = c.prompt(s2)
    assert second[:len(first)] == first
    call, result = second[len(first)], second[len(first) + 1]
    assert call.tool_call == ("scroll", {"think": "往下翻", "direction": "down"})
    assert result.role == "tool" and result.call_id == call.call_id
    assert "刚做的：滚动 往下" in result.content and "[e3] 第 3 条" in result.content
    assert "【网页】大类" in result.content and "`calc`" in result.content  # 后加的技能追加在后面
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
    assert len(small.prompt(_next(S1, done=("滚动 往下",)))) == 2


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
