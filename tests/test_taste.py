"""内容偏好：从人格来、进提示词、改了就跟着变、没设就不占地方。"""
from dataclasses import replace

from cyber_worker.engine import taste
from cyber_worker.engine.planner.prompt import system_prompt
from cyber_worker.engine.planner.situation import Situation

PERSONA = {"likes": ["科技", " 音乐 ", "科技"], "skips": ["微商"], "noTopics": ["政治"], "noPeople": ["张三"]}


def test_preferences_come_from_the_persona():
    t = taste.from_persona(PERSONA)
    assert t == taste.Taste(("科技", "音乐"), ("微商",), ("政治",), ("张三",))
    assert not taste.from_persona({}) and not taste.from_persona({"likes": None, "skips": [""]})


def test_only_what_is_set_is_written_and_nothing_set_writes_nothing():
    assert taste.block(taste.Taste()) == ""
    got = taste.block(taste.Taste(likes=("科技",)))
    assert "爱看：科技" in got and "- 不看：" not in got and "- 不理的人：" not in got


def test_the_planner_gets_the_preferences_in_the_fixed_part_of_the_prompt():
    s = Situation(task="刷会儿视频", operations=(), building=None, variables={}, done=(), screen=())
    assert "用户爱看什么" not in system_prompt(s)
    with_taste = system_prompt(replace(s, taste=taste.from_persona(PERSONA)))
    assert all(w in with_taste for w in ("爱看：科技、音乐", "不看：微商", "政治", "不理的人：张三"))
