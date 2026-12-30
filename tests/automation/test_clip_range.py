"""按内容剪下一段：找全开头结尾、前后多留、凑总长。"""
from __future__ import annotations

import json
import threading
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from cyber_worker.automation.agent.state import Run
from cyber_worker.automation.agent.tools import clip
from cyber_worker.automation.agent.tools.clip_cut import ClipCutTools, name_of
from cyber_worker.automation.media.auto_edit.__main__ import keep_only
from cyber_worker.automation.media.frame_probe import transition
from cyber_worker.automation.vision import grid_image
from cyber_worker.engine import clip_range, planner
from cyber_worker.engine.clip_range import Edge, Extent
from cyber_worker.engine.planner.situation import Rejected, Situation


class FakeLLM:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return json.dumps(self.answers.pop(0))


STEPS = [{"t": None, "think": "在后台查", "did": "搜索", "act_s": 1},
         {"t": 10.0, "think": "第 1 个是猫，往下", "did": "往上划", "act_s": 4.0},
         {"t": 30.0, "think": "第 2 个是狗，点开评论", "did": "点「评论」", "act_s": 3.0},
         {"t": 50.0, "think": "狗看完了，往下", "did": "往上划", "act_s": 5.0}]


def _jpg(_t=0):
    buf = BytesIO()
    Image.new("RGB", (64, 40), "gray").save(buf, "JPEG")
    return buf.getvalue()


def test_steps_give_the_step_that_brings_it_in_and_the_one_that_leaves():
    got = clip_range.from_steps(FakeLLM({"name": "狗", "seen": [2, 3], "enter": 1, "leave": 3}), "狗", STEPS)
    assert got == Extent(Edge(9.5, 14.5, 10.0, True), Edge(49.5, 55.5, 50.0, True))


@pytest.mark.parametrize("answer", [
    {"name": "", "seen": [], "enter": None, "leave": None}, {"name": "狗", "seen": [2], "enter": 3, "leave": 1},
    {"name": "狗", "seen": [2], "enter": 1, "leave": 9}, {"name": "鸟", "seen": [2], "enter": 1, "leave": 3},
    {"name": "狗", "seen": [2], "enter": 2, "leave": 3}])
def test_steps_that_make_no_sense_are_not_used(answer):
    assert clip_range.from_steps(FakeLLM(answer), "狗", STEPS) is None


def test_steps_may_reach_the_start_and_the_end_of_the_video():
    assert clip_range.from_steps(FakeLLM({"name": "狗", "seen": [2], "enter": 0, "leave": -1}), "狗", STEPS) == Extent(None, None)


def test_closing_a_panel_is_not_leaving_so_it_is_asked_once_more():
    first = {"name": "狗", "seen": [2], "enter": 1, "next": "狗的视频", "leave": 2}
    llm = FakeLLM(first, {**first, "next": "", "leave": -1})
    got = clip_range.from_steps(llm, "狗", STEPS)
    assert got is not None and got.end is None and len(llm.asked) == 2


def _shade(level: int) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (64, 36), (level, level, level)).save(buf, "JPEG")
    return buf.getvalue()


def _scene(lo: float, hi: float):
    """lo–hi 秒是一个景，别处是另一个景。"""
    return lambda ts: [_shade(20 if lo <= t <= hi else 220) for t in ts]


def test_frames_walk_outwards_until_the_content_changes():
    llm = FakeLLM({"same": [11, 12]}, {"same": [1]})  # 前面的图按时间排：11、12 是紧挨着的两张
    got = clip_range.from_frames(llm, "狗", (50.0, 52.0), 200.0, _scene(44.0, 55.0), grid_image.compose)
    assert got == Extent(Edge(41.0, 44.0, 44.0), Edge(55.0, 58.0, 55.0))


def test_frames_reach_the_edges_of_a_short_video():
    llm = FakeLLM({"same": [1]}, {"same": [1]})
    got = clip_range.from_frames(llm, "狗", (4.0, 6.0), 10.0, _scene(4.0, 6.0), grid_image.compose)
    assert got == Extent(None, None)


def test_the_model_shares_out_the_spare_seconds_but_the_total_holds():
    def share(answer, span=(100.0, 149.0), duration=300.0):
        return clip_range.share(FakeLLM(answer), "狗", span, 60.0, duration, lambda ts: [_jpg() for _ in ts], grid_image.compose)
    assert share({"before": 4, "why": "引子"}) == (4.0, 7.0, "引子")
    assert share({"before": 99})[:2] == (8.8, 2.2)           # 两头都要有一点
    assert share({"before": 0}, duration=152.0)[:2] == (8.0, 3.0)  # 后面只剩 3 秒：前面补上
    assert share({"nope": 1})[:2] == (5.5, 5.5)               # 问不成：平分


def test_transition_first_big_change_or_the_biggest():
    ts = [i / 10 for i in range(12)]
    diffs = [0.1, 0.1, 6, 7, 0.1, 0.1, 0.1, 0.1, 9, 8, 0.1, 0.1]
    assert transition(ts, diffs, True) == (0.2, 0.4)
    assert transition(ts, diffs, False) == (0.8, 1.0)
    assert transition(ts, [0.1] * 12, False) is None


def _plan(monkeypatch, args, given=(), span=(100.0, 149.0), duration=300.0):
    class Ranges:
        def from_steps(self, what, steps, near, summary):
            return None

        def from_frames(self, *a):
            return None

        def locate(self, *a):
            return []

        def share(self, what, s, length, duration, grab):
            return 4.0, length - (s[1] - s[0]) - 4.0, "引子"
    monkeypatch.setattr(clip, "probe", lambda *a: {"duration": duration})
    monkeypatch.setattr(clip, "complete", lambda *a: span)
    return clip.plan(Path("a.mp4"), "狗", list(given), args, Ranges(), lambda: False)


def test_no_padding_unless_asked_and_each_side_is_its_own(monkeypatch):
    assert _plan(monkeypatch, {}).spans == [(100.0, 149.0)]
    got = _plan(monkeypatch, {"pad_before": 5.0, "pad_after": 3.0})
    assert got.spans == [(95.0, 152.0)] and "前面多留了 5.0 秒，后面多留了 3.0 秒" in got.note
    got = _plan(monkeypatch, {"pad_before": 5.0}, span=(2.0, 30.0))
    assert got.spans == [(0.0, 30.0)] and "没有更多" in got.note


def test_filling_up_to_a_length(monkeypatch):
    assert _plan(monkeypatch, {"target": 60.0}).spans == [(96.0, 156.0)]
    assert _plan(monkeypatch, {"target": 60.0, "pad_before": 5.0}).spans == [(95.0, 155.0)]
    assert _plan(monkeypatch, {"target": 60.0, "pad_after": 3.0}).spans == [(92.0, 152.0)]
    assert "ask_user" in _plan(monkeypatch, {"target": 30.0}).error


def test_a_range_that_could_not_be_checked_falls_back_to_the_given_time(monkeypatch):
    got = _plan(monkeypatch, {}, given=[(110.0, 120.0)], span=None)
    assert got.spans == [(110.0, 120.0)] and "分不出" in got.note
    assert "video_find" in _plan(monkeypatch, {}, span=None).error


def test_keep_only_turns_clips_into_cuts():
    assert keep_only([(10, 20), (30, None)], 60) == [(0.0, 10), (20, 30)]
    assert keep_only([(0, 5)], 60) == [(5, None)]


def _check(args):
    s = Situation(task="把狗那段剪下来，2:10 以后的，前面留 5 秒后面留 3 秒", allowed_tools=("video_edit",))
    return planner.check({"tool": "video_edit", "think": "剪下来", "args": {"path": "/a.mp4", **args}}, s).args


def test_planner_form_for_clips():
    assert _check({"what": "狗", "pad_before": "5秒", "pad_after": 3}) == {
        "path": "/a.mp4", "what": "狗", "pad_before": 5.0, "pad_after": 3.0}
    assert _check({"clip": [["2:10", "end"]], "target": "1分钟"}) == {"path": "/a.mp4", "clip": [[130.0, None]], "target": 60.0}
    with pytest.raises(Rejected):
        _check({"what": "狗", "cuts": [["0", "10"]]})
    with pytest.raises(Rejected):
        _check({"what": "狗", "target": "1分钟", "pad_before": 5, "pad_after": 3})


def test_clip_times_must_come_from_somewhere_not_from_adding_seconds():
    def check(clip, task="小乌咔哇那段前面多留 5 秒"):
        s = Situation(task=task, allowed_tools=("video_edit",), history=(("剪下来", "剪好了，2:47–2:59，12 秒"),))
        args = {"path": "/a.mp4", "what": "狗", "clip": clip}
        return planner.check({"tool": "video_edit", "think": "剪", "args": args}, s).args["clip"]
    with pytest.raises(Rejected):
        check([["162", "182"]])
    assert check([["2:47", "2:59"]]) == [[167.0, 179.0]]
    assert check([["0", "60"]], "只要前一分钟") == [[0.0, 60.0]]
    assert check([["1:20", "1:50"]], "1 分 20 秒到 1:50 单独剪出来") == [[80.0, 110.0]]


@pytest.mark.parametrize("task, args, ok", [
    ("做个一分钟的，里面要有狗那段，前后你定", {"what": "狗", "pad_before": 10, "pad_after": 10}, False),
    ("做个一分钟的，里面要有狗那段，前后你定", {"what": "狗", "target": "60"}, True),
    ("狗那段前面留五秒，后面留三秒", {"what": "狗", "pad_before": 5, "pad_after": 3}, True),
    ("狗那段剪下来，前后你看着多留一点", {"what": "狗", "pad_before": 2, "pad_after": 2}, True),
    ("把狗那段剪下来", {"clip": [["2:47", "2:59"]]}, False),
    ("狗那段前面留 5 秒", {"clip": [["2:47", "2:59"]], "pad_before": 5}, False),
    ("把后半段剪下来", {"clip": [["2:47", "end"]]}, True),
    ("把狗那段剪下来", {"what": "狗", "clip": [["2:47", "2:59"]]}, True),
])
def test_seconds_the_user_never_said_are_sent_back(task, args, ok):
    def check():
        return planner.check({"tool": "video_edit", "think": "剪", "args": {"path": "/a.mp4", **args}},
                             Situation(task=task, allowed_tools=("video_edit",)))
    if ok:
        check()
    else:
        with pytest.raises(Rejected):
            check()


def test_with_a_total_length_made_up_padding_is_left_to_the_program():
    got = planner.check({"tool": "video_edit", "think": "剪", "args": {
        "path": "/a.mp4", "what": "狗", "target": "1分钟", "pad_before": 4, "pad_after": 7}},
        Situation(task="狗那段前面留 4 秒，凑够 1 分钟", allowed_tools=("video_edit",))).args
    assert got == {"path": "/a.mp4", "what": "狗", "target": 60.0, "pad_before": 4.0}


def test_locate_reads_the_whole_video_and_puts_the_best_place_first():
    """48 秒的视频每 3 秒一张：对得上的连成段，断开的分两段，最像的排第一。"""
    llm = FakeLLM({"hits": [{"n": 2, "see": "小孩在跑", "score": 0.6}, {"n": 9, "see": "女孩转圈", "score": 0.9},
                            {"n": 10, "score": 0.95}, {"n": 12, "score": 0.9}, {"n": 15, "score": 0.3}, {"n": 99, "score": 1}]},
                  {"best": 2, "same": []})
    got = clip_range.locate(llm, "小女孩跳舞", 48.0, lambda ts: [_jpg() for _ in ts], grid_image.compose)
    assert got == [(25.5, 34.5), (4.5, 4.5)] and "小女孩跳舞" in llm.asked[0][0].content
    assert clip_range.locate(llm, "狗", 48.0, lambda ts: [_jpg() for _ in ts], grid_image.compose, lambda: True) == []


def test_a_clip_the_record_does_not_mention_is_found_by_looking(monkeypatch):
    class Ranges:
        def locate(self, what, duration, grab, stop):
            return [(225.0, 310.0), (105.0, 120.0)]
    monkeypatch.setattr(clip, "probe", lambda *a: {"duration": 319.0})
    monkeypatch.setattr(clip, "complete", lambda v, what, near, *a: None if near is None else (224.7, 319.0))
    got = clip.plan(Path("a.mp4"), "小女孩跳舞", [], {}, Ranges(), lambda: False)
    assert got.spans == [(224.7, 319.0)] and "另外还有几处" in got.note and "1:45.0" in got.note


def test_one_misread_picture_does_not_end_the_part():
    """往后看：单独一张说不是同一段多半是看走眼，连着两张不是才算离开；到片尾都是就没有边界。"""
    llm = FakeLLM({"same": []}, {"same": [1, 2, 4, 5, 6, 7]})
    got = clip_range.from_frames(llm, "跳舞", (40.0, 60.0), 100.0, _scene(40.0, 60.0), grid_image.compose)
    assert got == Extent(Edge(37.0, 40.0, 40.0), Edge(81.0, 84.0, 81.0)) and "4 个画面" in llm.asked[0][0].content
    llm = FakeLLM({"same": []}, {"same": [1, 3]})
    assert clip_range.from_frames(llm, "跳舞", (40.0, 90.0), 100.0, _scene(40.0, 90.0),
                                  grid_image.compose).end is None


def test_padding_nobody_asked_for_is_dropped():
    s = Situation(task="把刷抖音那个录像里小女孩快乐跳舞那段剪下来", allowed_tools=("video_edit",))
    args = {"path": "/a.mp4", "what": "小女孩跳舞", "pad_before": 3, "pad_after": 3}
    assert planner.check({"tool": "video_edit", "think": "剪", "args": args}, s).args == {"path": "/a.mp4", "what": "小女孩跳舞"}


def test_candidates_are_compared_side_by_side_and_pieces_of_one_part_are_joined():
    """分开看时田边那处分更高；摆在一起比，跳舞的才对，盖了评论断成两截的并成一段。"""
    def locate(verdict):
        hits = [{"n": 2, "score": 0.95}, {"n": 8, "score": 0.8}, {"n": 14, "score": 0.8}]
        return clip_range.locate(FakeLLM({"hits": hits}, verdict), "跳舞", 48.0,
                                 lambda ts: [_jpg() for _ in ts], grid_image.compose)
    assert locate({"each": [], "best": 2, "same": [2, 3]}) == [(22.5, 40.5), (4.5, 4.5)]
    assert locate({"best": 3, "same": []})[0] == (40.5, 40.5)
    assert locate({"best": 0}) == []
    assert locate({"nope": 1})[0] == (4.5, 4.5)  # 比不成：照原来的顺序


def test_a_talking_head_is_not_searched_picture_by_picture():
    """从头到尾一个样子的画面分不出内容：不问模型，交给按台词对齐；换了景的照常看。"""
    from cyber_worker.engine.clip_range import looks_alike
    same, scenes = (lambda ts: [_shade(100 + i % 3) for i, _ in enumerate(ts)]), (lambda ts: [_shade(200) for _ in ts])
    assert looks_alike((30.0, 60.0), 300.0, [_shade(100)], same)
    assert not looks_alike((30.0, 60.0), 300.0, [_shade(100)], scenes)
    assert not looks_alike((5.0, 295.0), 300.0, [_shade(100)], same)  # 几乎整段视频：没有别处可比
    asked = []
    assert clip_range.from_frames(asked, "讲到妈妈", (30.0, 60.0), 300.0, same, None) is None and not asked


class _Cutter(ClipCutTools):
    """只换掉后台任务和子进程：一条条剪的顺序、编排、起名都走真的。"""

    def __init__(self, fail=()):
        self._lock, self.version, self.on_edit, self.clip_range, self.speech_models = threading.RLock(), 0, None, None, None
        self.asked, self.fail = [], fail

    def _touch(self):
        pass

    def _media_job(self, run, d, tool, title, short, cmd, told, waits, child):
        self.title, self.job = title, SimpleNamespace(stop=threading.Event(), step=SimpleNamespace(think="", count=None))
        return child(self.job, tool, cmd, told)

    def _media_child(self, job, tool, cmd, told):
        name = cmd[cmd.index("--title") + 1]
        self.asked.append((name, cmd[cmd.index("--clip") + 1], job.step.count))
        if name in self.fail:
            return "video_edit 失败：读不了"
        return told({"out": cmd[4], "title": name, "kept": 10, "clips": []})


def test_several_parts_are_cut_one_after_another_in_one_go(tmp_path, monkeypatch):
    """几段一次交代完：一条接一条剪，各用自己的内容做名字；哪条没剪成照实说，别的照剪。"""
    video = tmp_path / "长视频.mp4"
    monkeypatch.setattr(clip, "plan", lambda video, what, given, *a: clip.ClipPlan(given))
    parts = [{"what": "开场白", "clip": [[10.0, 20.0]]}, {"what": "做菜", "clip": [[30.0, 40.0]]},
             {"what": "收尾", "clip": [[50.0, 60.0]]}]
    run, rt = Run("r1", "0:10 到 0:20、0:30 到 0:40、0:50 到 1:00 各剪一条"), _Cutter(fail=("做菜",))
    said = rt._start_clip(run, SimpleNamespace(think="", args={"clips": parts}), video, tmp_path / "edits")
    assert rt.asked == [("开场白", "10.000-20.000", (1, 3)), ("做菜", "30.000-40.000", (2, 3)), ("收尾", "50.000-60.000", (3, 3))]
    assert rt.title == "剪出 3 条" and [c["title"] for c in run.cards] == ["开场白", "收尾"]
    assert "第 2 条「做菜」：video_edit 失败" in said and not said.startswith("video_edit 失败")


def test_parts_go_through_the_same_rules_as_a_single_clip():
    s = planner.Situation(task="这个视频挑几段各剪成一条", screen=(), done=("0:30–1:15 推门；3:15–4:00 吵架",),
                           allowed_tools=("video_edit",))

    def ask(parts):
        return planner.check({"tool": "video_edit", "args": {"path": "/a.mp4", "clips": parts}}, s)

    got = ask([{"what": "推门", "clip": [["0:30", "1:15"]]}, {"what": "吵架", "clip": [["3:15", "4:00"]]}]).args
    assert got["clips"] == [{"what": "推门", "clip": [[30.0, 75.0]]}, {"what": "吵架", "clip": [[195.0, 240.0]]}]
    with pytest.raises(planner.Rejected, match="第 2 条"):
        ask([{"what": "推门"}, {}])


def test_a_long_name_breaks_at_a_pause():
    assert name_of("算力租赁合同面临违约，多家巨头债务爆雷的风险又一次上升") == "算力租赁合同面临违约"
    assert name_of("开场白") == "开场白" and len(name_of("没有停顿的一长串内容" * 5)) == 24


def test_several_given_pieces_are_not_grown_into_one(monkeypatch):
    """一次给了好几段（都找准了）：照着剪，不再各自往两头找。"""
    got = _plan(monkeypatch, {}, given=[(22.0, 24.0), (40.0, 92.0)], span=(20.0, 110.0))
    assert got.spans == [(22.0, 24.0), (40.0, 92.0)]


def test_a_big_range_becomes_the_pieces_really_found_inside():
    pieces = [(23.0, 24.1), (40.6, 42.0), (49.3, 50.6), (107.9, 110.8)]
    assert clip.only_found([(22.0, 24.0), (40.0, 92.0)], pieces) == [(23.0, 24.1), (40.6, 42.0), (49.3, 50.6)]
    assert clip.only_found([(40.0, None)], pieces) == pieces[1:]
    assert clip.only_found([(5.0, 9.0)], pieces) == [(5.0, 9.0)] and clip.only_found([(1.0, 99.0)], []) == [(1.0, 99.0)]


def test_all_of_them_must_be_found_first():
    def check(task, **args):
        s = Situation(task=task, allowed_tools=("video_edit",))
        return planner.check({"tool": "video_edit", "think": "剪", "args": {"path": "/a.mp4", **args}}, s)
    with pytest.raises(Rejected, match="video_find"):
        check("把这个视频里最燃的片段全部找出来，按先后剪成一条", what="打戏")
    assert check("把狗那段剪下来", what="狗").args["what"] == "狗"
    assert check("把所有的打戏片段剪成一条", what="打戏", clip=[[20, 30], [40, 50]]).args["clip"]


def test_a_rounded_time_becomes_the_exact_time_of_the_shot_found():
    from cyber_worker.automation.agent.tools import clip
    assert clip.only_found([(22.0, 24.0)], [(23.02, 24.1), (45.3, 47.0)]) == [(23.02, 24.1)]
    assert clip.only_found([(15.0, 30.0)], [(23.02, 24.1)]) == [(15.0, 30.0)]  # 有意多留的不动
