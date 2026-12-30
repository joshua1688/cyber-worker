"""控制步骤（判断、重复、结束、AI 操作）：存得下、编号跟得上；运行逻辑还没做，不能当普通步骤跑过去。"""

from __future__ import annotations

import random

from fakes import FakeIO, MemoryAudit
from helpers import pattern, screen_with

from cyber_worker.automation.runner import CONTROL_NOT_YET, Runner, RunStatus
from cyber_worker.automation.schema import Ai, Click, End, If, Repeat, Workflow
from cyber_worker.automation.screenshot.storage import ScreenshotStorage

WINDOW = {"app": "Chrome", "width": 800, "height": 600}


def _workflow():
    return Workflow.model_validate({"name": "翻评论", "window": WINDOW, "steps": [
        {"id": "s09", "action": "click", "x": 1, "y": 1},
        {"id": "a", "action": "repeat", "until": "time", "minutes": 15},
        {"id": "b", "action": "if", "inside": "a", "cond": {"text": "展开 N 条回复"}},
        {"id": "c", "action": "click", "x": 2, "y": 2, "inside": "b"},
        {"id": "e", "action": "end", "inside": "b", "other": True, "reason": "没了", "bad": False},
        {"id": "f", "action": "ai", "goal": "选中 {地点}", "done_text": "路线"},
    ]})


def test_control_steps_load_with_their_own_types():
    f = _workflow()
    assert [type(s) for s in f.steps] == [Click, Repeat, If, Click, End, Ai]
    assert f.has_control
    plain = [{"id": "s1", "action": "click", "x": 1, "y": 1}]
    assert not Workflow.model_validate({"name": "x", "window": WINDOW, "steps": plain}).has_control


def test_renumber_keeps_what_is_inside_what():
    f = _workflow()
    f.renumber()
    assert [(s.id, s.inside) for s in f.steps] == [
        ("s01", None), ("s02", None), ("s03", "s02"), ("s04", "s03"), ("s05", "s03"), ("s06", None)]
    assert f.steps[4].other is True


def test_saved_and_loaded_back_unchanged(tmp_path):
    f = _workflow()
    f.dump(tmp_path / "x.yaml")
    back = Workflow.load(tmp_path / "x.yaml")
    assert back.steps[1].until == "time" and back.steps[1].minutes == 15
    assert back.steps[2].cond.text == "展开 N 条回复"
    assert back.steps[3].inside == "b" and back.steps[5].done_text == "路线"


def test_a_workflow_with_control_steps_refuses_to_run_and_says_why(tmp_path):
    io, audit = FakeIO(lambda: screen_with(pattern())), MemoryAudit()
    r = Runner(io, ScreenshotStorage(tmp_path / "s"), audit, rng=random.Random(0), sleep=lambda s: None)
    result = r.run(_workflow())
    assert result.status is RunStatus.FAILED and result.reason == CONTROL_NOT_YET
    assert not [c for c in io.calls if c[0] == "click"]  # 没有碰鼠标
    assert audit.entries[0].detail == CONTROL_NOT_YET


class _Ocr:
    """认出来的字：按顺序一屏一屏给（最后一屏一直给）。"""

    def __init__(self, *screens):
        self.screens = [list(s) for s in screens]

    def load(self):
        pass

    def read(self, img):
        from cyber_worker.automation.vision.ocr import TextBox
        words = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]
        return [TextBox(w, 10.0 * i, 10.0, 40.0, 12.0, 0.99) for i, w in enumerate(words)]


def _star_workflow():
    """给本项目点个赞的样子：已经赞过就结束（正常），没登录就结束（有问题），否则点。"""
    return Workflow.model_validate({"name": "点赞", "window": WINDOW, "steps": [
        {"id": "s1", "action": "if", "cond": {"text": "Starred"}},
        {"id": "s2", "action": "end", "inside": "s1", "reason": "已经赞过了", "bad": False},
        {"id": "s3", "action": "if", "cond": {"text": "Sign in"}},
        {"id": "s4", "action": "end", "inside": "s3", "reason": "要先登录"},
        {"id": "s5", "action": "click", "x": 5, "y": 5},
    ]})


def _runner(tmp_path, ocr):
    io, audit = FakeIO(lambda: screen_with(pattern())), MemoryAudit()
    r = Runner(io, ScreenshotStorage(tmp_path / "s"), audit, ocr=ocr, rng=random.Random(0), sleep=lambda s: None)
    return r, io, audit


def test_judge_takes_one_side_and_end_stops_there(tmp_path):
    r, io, audit = _runner(tmp_path, _Ocr(["Starred", "12"]))
    result = r.run(_star_workflow())
    assert result.status is RunStatus.OK and result.reason == "已经赞过了"
    assert not [c for c in io.calls if c[0] == "click"]  # 赞过了：不点（再点会取消）
    assert "画面上有「Starred」" in audit.entries[0].detail


def test_a_bad_end_is_a_failure_with_its_reason(tmp_path):
    r, io, _ = _runner(tmp_path, _Ocr(["Sign in", "Star"]))
    result = r.run(_star_workflow())
    assert result.status is RunStatus.FAILED and result.reason == "要先登录"
    assert not [c for c in io.calls if c[0] == "click"]


def test_when_no_condition_holds_the_steps_after_run(tmp_path):
    r, io, _ = _runner(tmp_path, _Ocr(["Star", "Fork"]))
    result = r.run(_star_workflow())
    assert result.status is RunStatus.OK and [c for c in io.calls if c[0] == "click"]


def test_else_branch_runs_only_when_the_condition_fails(tmp_path):
    workflow = Workflow.model_validate({"name": "x", "window": WINDOW, "steps": [
        {"id": "s1", "action": "if", "cond": {"text": "展开 N 条回复"}},
        {"id": "s2", "action": "click", "x": 5, "y": 5, "inside": "s1"},
        {"id": "s3", "action": "end", "inside": "s1", "other": True, "reason": "没有了", "bad": False},
    ]})
    r, io, _ = _runner(tmp_path, _Ocr(["展开 12 条回复"]))
    assert r.run(workflow).status is RunStatus.OK and [c for c in io.calls if c[0] == "click"]  # N = 任意数字
    r, io, _ = _runner(tmp_path, _Ocr(["收起"]))
    result = r.run(workflow)
    assert result.reason == "没有了" and not [c for c in io.calls if c[0] == "click"]
