"""控制步骤（判断、重复、结束、AI 操作）：存得下、编号跟得上；运行逻辑还没做，不能当普通步骤跑过去。"""

from __future__ import annotations

import random

from fakes import FakeIO, MemoryAudit
from helpers import pattern, screen_with

from cyber_worker.flow.runner import CONTROL_NOT_YET, Runner, RunStatus
from cyber_worker.flow.schema import Ai, Click, End, Flow, If, Repeat
from cyber_worker.flow.screenshot.storage import ScreenshotStorage

WINDOW = {"app": "Chrome", "width": 800, "height": 600}


def _flow():
    return Flow.model_validate({"name": "翻评论", "window": WINDOW, "steps": [
        {"id": "s09", "action": "click", "x": 1, "y": 1},
        {"id": "a", "action": "repeat", "until": "time", "minutes": 15},
        {"id": "b", "action": "if", "inside": "a", "cond": {"text": "展开 N 条回复"}},
        {"id": "c", "action": "click", "x": 2, "y": 2, "inside": "b"},
        {"id": "e", "action": "end", "inside": "b", "other": True, "reason": "没了", "bad": False},
        {"id": "f", "action": "ai", "goal": "选中 {地点}", "done_text": "路线"},
    ]})


def test_control_steps_load_with_their_own_types():
    f = _flow()
    assert [type(s) for s in f.steps] == [Click, Repeat, If, Click, End, Ai]
    assert f.has_control
    plain = [{"id": "s1", "action": "click", "x": 1, "y": 1}]
    assert not Flow.model_validate({"name": "x", "window": WINDOW, "steps": plain}).has_control


def test_renumber_keeps_what_is_inside_what():
    f = _flow()
    f.renumber()
    assert [(s.id, s.inside) for s in f.steps] == [
        ("s01", None), ("s02", None), ("s03", "s02"), ("s04", "s03"), ("s05", "s03"), ("s06", None)]
    assert f.steps[4].other is True


def test_saved_and_loaded_back_unchanged(tmp_path):
    f = _flow()
    f.dump(tmp_path / "x.yaml")
    back = Flow.load(tmp_path / "x.yaml")
    assert back.steps[1].until == "time" and back.steps[1].minutes == 15
    assert back.steps[2].cond.text == "展开 N 条回复"
    assert back.steps[3].inside == "b" and back.steps[5].done_text == "路线"


def test_a_flow_with_control_steps_refuses_to_run_and_says_why(tmp_path):
    io, audit = FakeIO(lambda: screen_with(pattern())), MemoryAudit()
    r = Runner(io, ScreenshotStorage(tmp_path / "s"), audit, rng=random.Random(0), sleep=lambda s: None)
    result = r.run(_flow())
    assert result.status is RunStatus.FAILED and result.reason == CONTROL_NOT_YET
    assert not [c for c in io.calls if c[0] == "click"]  # 没有碰鼠标
    assert audit.entries[0].detail == CONTROL_NOT_YET
