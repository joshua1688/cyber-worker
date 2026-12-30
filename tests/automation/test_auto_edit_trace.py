"""按执行记录剪（干等、重试、连着的一串）和按画面认打转。"""
from __future__ import annotations

from itertools import pairwise

import numpy as np

from cyber_worker.automation.media.auto_edit import agent_trace, loops, plan
from cyber_worker.automation.media.auto_edit.signals import STEP, Visual


def _step(t, tool, think=5.0, act=1.0, ok=True, args=None, did=""):
    return {"t": t, "tool": tool, "read_s": 0.5, "think_s": think, "act_s": act, "ok": ok, "args": args or {}, "did": did}


def test_waits_end_when_the_step_starts_acting_and_look_tools_wait_while_acting():
    trace = {"steps": [_step(0, "click", think=1.0), _step(10, "click", think=6.0), _step(20, "zoom", think=3.0, act=8.0),
                       _step(None, "open")]}
    assert agent_trace.waits(trace, 100) == [(3.5, 10), (16.5, 28)]


def test_looking_and_then_thinking_is_one_wait():
    trace = {"steps": [_step(20, "zoom", think=3.0, act=8.0), _step(33.5, "click", think=5.0)]}
    assert agent_trace.waits(trace, 100) == [(16.5, 33.5)]


def test_a_burst_is_the_acting_part_right_after_the_decision():
    trace = {"steps": [_step(20, "steps", think=6.0, act=5.0), _step(40, "steps", act=1.0)]}
    assert agent_trace.bursts(trace, 100) == [(20, 25)]
    assert agent_trace.waits(trace, 100) == [(13.5, 20), (34.5, 40)]  # 动手的时候不算等


def test_a_failed_step_redone_later_and_an_identical_repeat_are_cut():
    trace = {"steps": [_step(0, "drag", ok=False), _step(10, "zoom"), _step(20, "drag"),
                       {**_step(30, "click", args={"ref": 3}, did="点「好」"), "idle": True},
                       _step(35, "click", args={"ref": 3}, did="点「好」"),
                       _step(40, "finish")]}
    got = [(c.start, c.end, c.kind) for c in agent_trace.retries(trace, 50)]
    assert got == [(0, 10, agent_trace.RETRY), (30, 35, agent_trace.RETRY)]


def test_scrolling_on_is_not_a_repeat_because_each_time_shows_something_new():
    trace = {"steps": [_step(0, "swipe", args={"direction": "up"}, did="往上划"),
                       _step(10, "swipe", args={"direction": "up"}, did="往上划"), _step(20, "finish")]}
    assert agent_trace.retries(trace, 30) == []


def test_speed_up_moves_a_burst_into_fast_forward():
    p = plan.speed_up(plan.Plan(duration=20.0, spans=[[0.0, 20.0]]), [(5.0, 9.0)], 2.0, agent_trace.BURST)
    assert p.spans == [[0.0, 5.0], [9.0, 20.0]] and p.ff == [[5.0, 9.0, 2.0]] and round(p.kept, 1) == 18.0


def _frames(pattern):
    looks = {"A": 0, "B": 120, "C": 240}
    seq = [looks[c] for c in pattern for _ in range(int(5 / STEP))]
    look = np.array([np.full((27, 48), v, np.int16) for v in seq])
    return Visual(np.arange(len(seq)) * STEP, np.zeros(len(seq)), np.zeros(len(seq)), look)


def test_going_round_the_same_screens_keeps_only_the_last_round():
    cuts = loops.loops(_frames("ABABAC"), [])
    assert len(cuts) == 1 and cuts[0].start == 0 and cuts[0].end == 10.0 and cuts[0].kind == loops.KIND


def test_coming_back_once_is_not_a_loop_and_talk_protects_it():
    assert loops.loops(_frames("ABAC"), []) == []
    assert loops.loops(_frames("ABABAC"), [{"start": 3.0, "end": 6.0, "text": "我们来看"}]) == []


def test_arbiter_splits_a_recording_by_its_steps_and_reads_the_models_verdicts():
    from cyber_worker.automation.media.auto_edit import arbiter
    trace = {"steps": [_step(0, "open", did="打开网页"), _step(10, "zoom", did="放大看题"), _step(20, "click", ok=False),
                       _step(30, "finish")]}
    segs = arbiter.segments([], trace, 40.0)
    assert [(s["start"], s["end"]) for s in segs] == [(0, 10), (10, 20), (20, 30), (30, 40)]
    assert "（没成）" in segs[2]["text"]
    p = plan.Plan(duration=40.0, spans=[[0.0, 40.0]])
    reply = {"cuts": [{"i": 2, "do": "drop", "why": "白等"}, {"i": 3, "do": "unsure"}, {"i": 9, "do": "drop"}]}
    seen = []
    got = arbiter.judge(segs, p, 20.0, "", lambda sys, user: seen.append(user) or reply, keep=[(25.0, 28.0)])
    assert got[1] == (arbiter.DROP, "白等") and got[2] == (arbiter.KEEP, "你说留着") and got[0][0] == arbiter.KEEP
    assert "要压到 0:20" in seen[0] and "还要再省 20 秒" in seen[0]


def test_unsure_parts_are_kept_once_the_user_decided_and_listed_otherwise():
    from cyber_worker.automation.media.auto_edit import arbiter
    v = [(arbiter.DROP, ""), (arbiter.UNSURE, "可能重复"), (arbiter.KEEP, "")]
    assert arbiter.marks(v, decided=False) == [(1, ""), (3, "可能重复"), (5, "")]
    assert arbiter.marks(v, decided=True)[1][0] == 5
    segs = [{"start": a, "end": b, "text": t} for a, b, t in ((0.0, 5.0, "a"), (5.0, 15.0, "b"), (15.0, 20.0, "c"))]
    rows = arbiter.unsure_rows(segs, v, plan.Plan(duration=20.0, spans=[[0.0, 20.0]]))
    assert rows == [{"from": 5.0, "to": 15.0, "text": "b", "why": "可能重复", "save": 10.0}]


def test_a_model_that_cannot_be_asked_keeps_everything():
    from cyber_worker.automation.media.auto_edit import arbiter
    segs = [{"start": 0.0, "end": 5.0, "text": "a"}]
    assert arbiter.judge(segs, plan.Plan(duration=5.0, spans=[[0.0, 5.0]]), 2.0, "", None) == [(arbiter.KEEP, "")]


def test_a_generous_target_is_filled_by_keeping_more_of_each_idle_stretch():
    from cyber_worker.automation.media.auto_edit.__main__ import FILL_HIGH, FILL_LOW, _fill
    n = int(200 / 0.02)
    vis = Visual(np.arange(0, 200, STEP), np.zeros(400), np.zeros(400))
    tight = plan.decide(np.full(n, -120.0), 0.02, vis, [], [], 200.0)
    got = _fill(lambda loose: plan.decide(np.full(n, -120.0), 0.02, vis, [], [], 200.0, loose=loose), 120.0)
    assert tight.kept < 60 and 120 * FILL_LOW <= got.kept <= 120 * FILL_HIGH


def test_waits_are_fast_forwarded_first_and_the_picture_never_jumps():
    from cyber_worker.automation.media.auto_edit import condense
    p = condense.quicken(plan.Plan(duration=100.0, spans=[[0.0, 100.0]]), [], 70.0, [(10.0, 50.0)], agent_trace.WAIT)
    assert p.ff and all(a >= 10.0 and b <= 50.0 for a, b, _ in p.ff) and round(p.kept, 1) == 70.0
    covered = sorted([*([a, b] for a, b in p.spans), *([a, b] for a, b, _ in p.ff)])
    assert covered[0][0] == 0.0 and covered[-1][1] == 100.0 and all(x[1] == y[0] for x, y in pairwise(covered))
    assert [r["kind"] for r in p.removed] == [agent_trace.WAIT]


def test_parts_with_sound_are_never_fast_forwarded_so_the_clicks_stay_audible():
    from cyber_worker.automation.media.auto_edit import condense
    db = np.full(int(100 / 0.02), -120.0)
    db[int(20 / 0.02):int(22 / 0.02)] = -10.0  # 一下点击声
    sounds = plan.sound_spans(db, 0.02)
    assert sounds and sounds[0][0] < 20.0 < 22.0 < sounds[0][1]
    p = condense.quicken(plan.Plan(duration=100.0, spans=[[0.0, 100.0]]), [], 60.0, sounds=sounds)
    assert not any(a < 22.0 and b > 20.0 for a, b, _ in p.ff)
    assert any(a <= 20.0 and b >= 22.0 for a, b in p.spans)
