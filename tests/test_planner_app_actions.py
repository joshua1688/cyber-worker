"""软件操作清单按需加载：平时只列名字，参数用到那一类才给；没加载就写的 app_do 不执行，先补用法。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from cyber_worker.engine.planner import Conversation, Rejected, Situation, check, describe, system_prompt
from cyber_worker.engine.planner.app_actions import index_lines
from cyber_worker.engine.planner.conversation import update
from cyber_worker.studio.commands import agent_actions

ALL = agent_actions()
S = Situation(task="把音效关了", actions=ALL)


def do(action: str, args: dict | None = None, **more) -> dict:
    return {"tool": "app_do", "think": "x", "args": {"action": action, "args": args or {}, **more}}


def test_the_index_names_everything_but_leaves_out_the_parameters():
    text = "\n".join(index_lines(S))
    assert text in system_prompt(S)
    full = sum(len(t) for _, t, *_ in ALL)
    assert all(name in text for name, *_ in ALL)
    assert "play_sounds" not in text and "操作音效" in text  # 能改哪些设置看得到，怎么写看不到
    assert len(text) < full * 0.45


def test_a_short_list_is_shown_whole():
    few = Situation(task="x", actions=ALL[:3])
    assert ALL[0][1] in system_prompt(few)


def test_calling_before_loading_loads_instead_of_running():
    d = check(do("setting.set", {"key": "play_sounds", "value": False}), S)
    assert d.tool == "use_skill" and d.args == {"name": "app.setting", "open": ["setting"]}
    ready = replace(S, opened=("setting",))
    assert check(do("setting.set", {"key": "play_sounds", "value": False}), ready).tool == "app_do"


def test_every_group_in_a_batch_is_loaded_at_once():
    d = check(do("setting.set", {"key": "play_sounds"}, more=[{"action": "persona.stat", "args": {"name": "话量"}}]), S)
    assert d.args["open"] == ["setting", "persona"]


def test_no_parameters_or_documented_ones_run_right_away():
    assert check(do("chat.clear"), S).tool == "app_do"
    assert check(do("action.undo", {"id": ""}), S).tool == "app_do"
    assert check(do("screen.dark", {"on": True}), S).tool == "app_do"  # 本来就没有参数：多写了也不用加载
    assert "action.undo* " in system_prompt(S) and "chat.clear* " in system_prompt(S) and "video.rename* " not in system_prompt(S)
    assert check(do("schedule.add", {"say": "看一下评论", "at": "09:00"}), S).tool == "app_do"


def test_loading_by_name():
    load = {"tool": "use_skill", "think": "x", "args": {"name": "app.video"}}
    assert check(load, S).args["open"] == ["video"]
    with pytest.raises(Rejected, match="已经给你了"):
        check(load, replace(S, opened=("video",)))
    with pytest.raises(Rejected, match="没有「nope」"):
        check({**load, "args": {"name": "app.nope"}}, S)


def test_usage_is_appended_and_nothing_before_it_changes():
    convo = Conversation()
    before = convo.prompt(S)
    convo.answered(do("setting.set", {"key": "x"}))
    after = convo.prompt(replace(S, opened=("setting",)))
    assert after[:len(before)] == before
    assert "play_sounds" in after[-1].content and "没有执行" in after[-1].content
    assert "video.rename" not in after[-1].content.split("已加载的软件操作用法")[1]


def test_usage_is_not_repeated_on_the_next_step():
    s = replace(S, opened=("setting",))
    assert "play_sounds" not in update(s, replace(s, done=("改了：音效关了",)))
    assert "play_sounds" in describe(s)
