"""控制步骤（判断、重复、结束）：存得下、编号跟得上，该走哪边走哪边，该停就停。AI 操作见 test_ai_step。"""

from __future__ import annotations

import random

import numpy as np
import pytest
from fakes import FakeIO, MemoryAudit
from helpers import pattern, screen_with

from cyber_worker.automation import control
from cyber_worker.automation.runner import SEND_IN_LOOP, Runner, RunStatus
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


class _Ocr:
    """认出来的字：按顺序一屏一屏给（最后一屏一直给）。"""

    def __init__(self, *screens):
        self.screens = [list(s) for s in screens]

    def load(self):
        pass

    def read(self, img):
        from cyber_worker.automation.vision.ocr import TextBox
        words = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]
        return [TextBox(w, 10.0 * i, 100.0, 40.0, 12.0, 0.99) for i, w in enumerate(words)]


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


def _loop(*inside, **repeat):
    return Workflow.model_validate({"name": "x", "window": WINDOW, "steps": [
        {"id": "s1", "action": "repeat", **repeat}, *({"inside": "s1", **x} for x in inside),
        {"id": "s9", "action": "key", "combo": "esc"}]})


CLICK = {"id": "s2", "action": "click", "x": 5, "y": 5}


def _clicks(io):
    return sum(c[0] == "click" for c in io.calls)


def test_repeat_a_number_of_times_then_goes_on(tmp_path):
    r, io, audit = _runner(tmp_path, _Ocr(["a"]))
    result = r.run(_loop(CLICK, until="count", times=3))
    assert result.status is RunStatus.OK and _clicks(io) == 3 and ("combo", "esc") in io.calls
    assert result.steps_done == 3  # 做了多少遍都只算一步
    said = [e.detail for e in audit.entries if e.step_id == "s1"]
    assert said == ["第 1 遍", "第 2 遍", "第 3 遍", "做够次数了，一共做了 3 遍"]


def test_repeat_until_words_show_up_checks_before_each_round(tmp_path):
    r, io, _ = _runner(tmp_path, _Ocr(["加载中"], ["加载中"], ["没有更多了"]))
    assert r.run(_loop(CLICK, until="see", cond={"text": "没有更多"})).status is RunStatus.OK and _clicks(io) == 2
    r, io, _ = _runner(tmp_path, _Ocr(["没有更多了"]))
    r.run(_loop(CLICK, until="see", cond={"text": "没有更多"}))
    assert _clicks(io) == 0  # 一开始就有：一遍也不做


def test_words_that_never_show_up_stop_the_run_instead_of_going_on(tmp_path):
    r, io, _ = _runner(tmp_path, _Ocr(["加载中"]))
    result = r.run(_loop(CLICK, until="see", cond={"text": "没有更多"}, max_times=4))
    assert result.status is RunStatus.ABORTED and "没有更多" in result.reason and _clicks(io) == 4
    assert ("combo", "esc") not in io.calls


def test_repeat_for_some_minutes(tmp_path):
    now = [0.0]
    r, io, _ = _runner(tmp_path, _Ocr(["a"]))
    r.clock = lambda: now[0]
    click = io.click
    io.click = lambda b: (click(b), now.__setitem__(0, now[0] + 50))
    r.run(_loop(CLICK, until="time", minutes=2, max_times=1))
    assert _clicks(io) == 3  # 0、50、100 秒各开始一遍；「最多」只管另外两种


def test_repeat_until_it_no_longer_scrolls(tmp_path):
    page = [0]

    def screen():
        img = np.full((600, 800, 3), 255, np.uint8)
        img[50 + page[0] * 60:90 + page[0] * 60, 100:700] = 0
        return img
    r, io, audit = _runner(tmp_path, _Ocr(["a"]))
    io.screen = screen
    io.scroll = lambda dy, dx=0: page.__setitem__(0, min(4, page[0] + 1))
    result = r.run(_loop({"id": "s2", "action": "scroll", "dy": 1}, until="end"))
    assert result.status is RunStatus.OK and page[0] == 4
    assert "滚不动了，一共做了 5 遍" in [e.detail for e in audit.entries]


def test_loops_nest(tmp_path):
    inner = Workflow.model_validate({"name": "x", "window": WINDOW, "steps": [
        {"id": "s1", "action": "repeat", "until": "count", "times": 2},
        {"id": "s2", "action": "repeat", "until": "count", "times": 3, "inside": "s1"},
        {"id": "s3", "action": "click", "x": 5, "y": 5, "inside": "s2"},
        {"id": "s4", "action": "key", "combo": "esc", "inside": "s1"}]})
    r, io, _ = _runner(tmp_path, _Ocr(["a"]))
    assert r.run(inner).status is RunStatus.OK
    assert _clicks(io) == 6 and io.calls.count(("combo", "esc")) == 2


def test_the_branch_taken_can_differ_every_round(tmp_path):
    # 每一遍读两次：「重复」开头一次、「判断」一次
    r, io, _ = _runner(tmp_path, _Ocr([], ["展开"], [], ["收起"], [], ["展开"], []))
    r.run(_loop({"id": "s2", "action": "if", "cond": {"text": "展开"}},
                {**CLICK, "id": "s3", "inside": "s2"}, until="count", times=3))
    assert _clicks(io) == 2


def test_end_inside_a_loop_stops_everything(tmp_path):
    r, io, _ = _runner(tmp_path, _Ocr(["a"]))
    result = r.run(_loop(CLICK, {"id": "s3", "action": "end", "reason": "够了", "bad": False}, until="count", times=9))
    assert result.ended and result.reason == "够了" and _clicks(io) == 1


def test_an_end_can_say_it_stopped_for_a_login(tmp_path):
    r, *_ = _runner(tmp_path, _Ocr(["Sign in"]))
    end = {"id": "s1", "action": "end", "reason": "要先登录", "login": True}
    for bad in (True, False):
        flow = Workflow.model_validate({"name": "x", "window": WINDOW, "steps": [{**end, "bad": bad}]})
        assert r.run(flow).login is bad


def test_sending_inside_a_loop_is_refused_before_anything_moves(tmp_path):
    r, io, _ = _runner(tmp_path, _Ocr(["a"]))
    send = {"id": "s2", "action": "key", "combo": "enter", "sends": True, "expected_page": "chat"}
    result = r.run(_loop(send, until="count", times=2))
    assert result.status is RunStatus.FAILED and result.reason == SEND_IN_LOOP and not io.calls


@pytest.mark.parametrize("words", ["操作太频繁，请稍后再试", "请完成安全验证", "拖动下方滑块完成拼图"])
def test_a_loop_stops_when_the_site_pushes_back(tmp_path, words):
    r, io, _ = _runner(tmp_path, _Ocr(["a"], [words]))
    result = r.run(_loop(CLICK, until="count", times=9))
    assert result.status is RunStatus.ABORTED and words in result.reason and _clicks(io) == 1


def test_an_empty_loop_says_what_to_do(tmp_path):
    r, *_ = _runner(tmp_path, _Ocr(["a"]))
    result = r.run(_loop(until="count", times=2))
    assert result.status is RunStatus.FAILED and "还没有步骤" in result.reason


def test_still_ignores_a_small_moving_part_but_not_new_lines():
    from cyber_worker.automation.vision.ocr import TextBox
    a = np.full((600, 800, 3), 255, np.uint8)
    b = a.copy()
    b[:100, :300] = 0  # 右上角的动图
    rows = [TextBox(f"第 {i} 行", 10.0, 20.0 * i, 50.0, 12.0, 0.99) for i in range(20)]
    screens = {id(a): rows, id(b): rows}
    assert control.still(a, b, lambda img: screens[id(img)]) and not control.still(a, b)
    screens[id(b)] = rows[4:] + [TextBox(f"新 {i}", 10.0, 900.0, 50.0, 12.0, 0.99) for i in range(4)]
    assert not control.still(a, b, lambda img: screens[id(img)])


def test_reading_while_scrolling_keeps_the_overlap_once():
    from cyber_worker.automation.runner import ReadResult
    from cyber_worker.automation.vision.avatars import Block

    def screen(*words):
        return ReadResult("s2", [Block("text", w, 0, 0, 1, 1) for w in words])

    def kept(*screens):
        reads = []
        for s in screens:
            Runner._keep(reads, s, True)
        return [b.text for r in reads for b in r.blocks]
    assert kept(screen(*"abcd"), screen(*"cdef"), screen(*"cdef"), screen(*"efg")) == list("abcdefg")
    assert kept(screen(*"efgh"), screen(*"cdef"), screen(*"abcd")) == list("abcdefgh")  # 往上翻
    first, second = screen("第1 条：好", "第 2 条：好"), screen("第 2 条:好", "第 3 条：好")
    assert kept(first, second) == ["第1 条：好", "第 2 条：好", "第 3 条：好"]  # 空格、全半角不一样也认得


def test_ending_on_a_security_check_is_not_done(tmp_path):
    steps = [{"id": "s1", "action": "key", "combo": "esc"}]
    flow = {"name": "x", "window": WINDOW, "steps": steps}
    r, _, audit = _runner(tmp_path, _Ocr(["系统安全验证", "请输入验证码："]))
    result = r.run(Workflow.model_validate(flow))
    assert result.status is RunStatus.ABORTED and "系统安全验证" in result.reason and result.ended
    assert audit.entries[-1].step_id == "s1" and audit.entries[-1].detail == result.reason
    assert r.run(Workflow.model_validate(flow), dry_run=True).status is RunStatus.OK
    from cyber_worker.automation.vision.ocr import TextBox
    assert not control.blocked([TextBox("系统安全验证", 90.0, 20.0, 80.0, 14.0, 0.99)], 1.0)  # 别的标签页的名字
    assert control.blocked([TextBox("安全验证...", 90.0, 200.0, 80.0, 14.0, 0.99)], 2.0)
    r, *_ = _runner(tmp_path, _Ocr(["海贼王", "共 3 条"]))
    assert r.run(Workflow.model_validate(flow)).status is RunStatus.OK
    r, *_ = _runner(tmp_path, _Ocr(["安全验证"]))  # 发过东西的：报没做成会让人再发一遍
    steps[0] |= {"combo": "enter", "sends": True}
    assert not r.run(Workflow.model_validate(flow)).ended
