"""口播的分镜：认同一个场景、写字幕、按重点分行；挑重点台词的核对和超时。"""
from itertools import pairwise

import cv2
import numpy as np
import pytest

from cyber_worker.automation.agent.tools.media import brief_text, talk_joined
from cyber_worker.automation.media import subtitle_stack as st
from cyber_worker.automation.media import talking_head as th
from cyber_worker.automation.media import video_brief
from cyber_worker.engine import highlights
from cyber_worker.engine.ports.llm import LLMUnavailable
from cyber_worker.engine.ports.speech import Segment

H, W = 180, 320


def room() -> np.ndarray:
    """有明暗变化的背景。"""
    img = np.zeros((H, W, 3), np.uint8)
    img[..., 0] = np.linspace(20, 220, W, dtype=np.uint8)
    img[..., 1] = np.linspace(200, 40, H, dtype=np.uint8)[:, None]
    return img


def same(frames) -> bool:
    s = th.Stillness()
    for t, f in enumerate(frames):
        s.add(float(t), f)
    return s.same()


def person(t: int, reach: int) -> np.ndarray:
    """背景前面有个人，左右晃 reach 个像素。"""
    img, x = room(), 130 + int(reach * np.sin(t * 1.7))
    cv2.rectangle(img, (x, 50), (x + 70, H), (240, 230, 235), -1)
    return img


def slide(t: int) -> np.ndarray:
    """底色不变，每 20 秒换一页，页内一动不动。"""
    img, page = room(), t // 20
    cv2.rectangle(img, (70 + 15 * (page % 4), 40), (210 + 10 * (page % 3), 120), (250, 250, 250 - 60 * (page % 4)), -1)
    return img


def test_a_person_talking_counts_even_when_moving_a_lot():
    assert same(person(t, 4) for t in range(90))
    assert same(person(t, 30) for t in range(90))


def test_cutaways_and_slides_do_not_count():
    other = room()[::-1, ::-1].copy()
    assert not same(other if t % 30 < 8 else person(t, 4) for t in range(90))
    assert not same(slide(t) for t in range(160))


def test_it_must_be_mostly_talk():
    said = [Segment(k * 10.0, k * 10.0 + 8, "话") for k in range(6)]
    assert th.talks(said, 60) and not th.talks(said[:2], 60) and not th.talks(said, 20)


def test_written_captions_drop_fillers_and_fit_a_line():
    frames = [(0.0, room())]
    got = th._written(Segment(0, 5, "呃，我以为他是好人，但实际上他是狼，然后。"), frames, 0, 9)
    assert [c.text for c in got] == ["我以为他是好人", "但实际上他是狼"]


def test_a_line_cut_by_the_bottom_edge_is_kept_down_to_the_edge():
    img = np.full((360, 640, 3), 60, np.uint8)
    cv2.putText(img, "HELLO WORLD", (200, 346), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 6)
    cv2.putText(img, "HELLO WORLD", (200, 346), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    band = st.find_band(img)
    assert band is not None and not st.runs_off(img, band)
    img[band.bottom + 1:, 316:324] = 0
    img[band.bottom + 1:, 319:321] = 255  # 第二行只露出一根细竖
    assert st.runs_off(img, band)


def test_rows_cover_the_whole_video_and_join_back_to_one_per_moment():
    said = [Segment(k * 5.0, k * 5.0 + 5, f"第{k}句。") for k in range(20)]
    pic = room()
    found = [th.Moment(10, pic, pic, ["甲"]), th.Moment(60, pic, pic, ["乙"])]
    rows = th.rows_of(found, [("a.jpg", "a-frame.jpg"), ("b.jpg", "b-frame.jpg")], said, 100)
    assert rows[0]["start"] == 0 and rows[-1]["end"] == 100
    assert all(a["end"] == b["start"] for a, b in pairwise(rows))
    card = talk_joined(rows)
    assert [(r["index"], r["at"], r["quotes"], r["frame"]) for r in card] == [
        (1, 10, ["甲"], "a-frame.jpg"), (2, 60, ["乙"], "b-frame.jpg")]


@pytest.mark.parametrize("raw, want", [
    ({"moments": [{"id": 5}, {"id": 2}]}, [5, 2]),             # 照模型给的先后
    ({"moments": [{"id": 2}, {"id": "2"}, 3]}, [2, 3]),        # 重复的只算一次
    ({"moments": [{"id": 40}]}, []),
])
def test_picked_numbers_are_checked(raw, want):
    assert highlights.check(raw, 1, 10, 5)[0] == want


class Scripted:
    """按顺序回答的假模型。"""
    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)

    def chat(self, messages, **kw):
        assert not kw["think"]
        return self.answers.pop(0)


def test_picks_that_do_not_read_well_alone_are_dropped():
    said = [(0, "一"), (5, "二"), (9, "三")]
    chosen = '{"moments": [{"id": 3}, {"id": 1}]}'
    one_bad = '{"checks": [{"id": 1, "ok": true}, {"id": 2, "ok": false}]}'
    both_bad = one_bad.replace("true", "false")
    nothing = '{"moments": []}'
    assert highlights.pick(Scripted(chosen, one_bad, nothing, nothing), "视频", said, 60) == [2]
    assert highlights.pick(Scripted(chosen, both_bad, nothing, nothing), "视频", said, 60) == [2, 0]  # 全不合格才用没过的


def test_another_round_fills_up_from_what_is_left():
    said = [(k * 5.0, x) for k, x in enumerate("一二三四")]
    ok = '{"checks": [{"id": 1, "ok": true}, {"id": 2, "ok": true}]}'
    rounds = ('{"moments": [{"id": 3}, {"id": 1}]}', ok, '{"moments": [{"id": 2}, {"id": 1}]}', ok)  # 第二轮只剩「二」「四」
    assert highlights.pick(Scripted(*rounds), "视频", said, 60) == [2, 0, 3, 1]


def test_written_lines_fill_the_cell():
    assert th._spread(["当时 就跟他分手的时候", "我哭了一个月"], 3) == ["当时 就", "跟他分手的时候", "我哭了一个月"]
    assert th._spread(["我本来不想说，后来还是说了"], 2) == ["我本来不想说", "后来还是说了"]
    assert len(th._spread(["之前确实也谈过一个", "三年的女朋友", "我不避讳"], 4)) == 4


def test_a_short_clause_never_stands_alone_on_a_line():
    lines = th._lines("当时，就跟他在外面分手的时候啊，我一个人哭了一个月。", 11)
    assert all(3 < len(th._plain(x)) <= 11 for x in lines) and lines[0].startswith("当时，")


def test_a_pick_that_goes_on_from_the_line_before_is_dropped():
    checks = '{"checks": [{"id": 1, "head": "缺了", "tail": "说完", "ok": true}, ' \
             '{"id": 2, "head": "清楚", "tail": "说完", "ok": true}]}'
    assert highlights.review(Scripted(checks), [(0, "一"), (5, "二")], [0, 1]) == [1]


def test_the_reviewer_sees_what_was_said_before_and_after():
    asked = []

    class Seen(Scripted):
        def chat(self, messages, **kw):
            asked.append(messages[-1].content)
            return super().chat(messages, **kw)
    ok = '{"checks": [{"id": 1, "ok": true}]}'
    first_two = Seen('{"moments": [{"id": 1}]}', ok, '{"moments": [{"id": 2}]}', ok, *['{"moments": []}'] * 2)
    passages = [(0, "场景能吃得下饭"), (5, "我一个人也很好"), (9, "是因为有氛围")]
    around = [("在学校食堂那种", "因为有氛围"), ("", ""), ("", "")]
    got = highlights.pick(first_two, "视频", passages, 60, around=around, first=[1])
    assert got == [1, 2]                                   # 先只从没缺字的里挑，再从剩下的里挑
    assert "场景" not in asked[0] and "前面是：没有" in asked[1]


def said(*texts: str) -> list[Segment]:
    return [Segment(k * 4.0, k * 4.0 + 3, x) for k, x in enumerate(texts)]


def read(found: list[th.Passage], clauses: list[Segment]) -> list[str]:
    return ["".join(clauses[i].text for i in p.clauses) for p in found]


def test_passages_do_not_stop_halfway_or_repeat():
    clauses = said("我进去的时候啊，", "屋里一个人都没有。", "然后呢，", "我就在门口等了很久。", "我不喜欢这样不喜欢这样。")
    got = read(th.passages(clauses, None, 11, 1), clauses)
    assert got and all(x.endswith(("没有。", "很久。")) for x in got) and not any("不喜欢" in x for x in got)


def test_passages_all_have_the_same_number_of_captions_and_skip_cut_ones():
    clauses = said(*(f"第{x}句话已经完整地说完了。" for x in "甲乙丙丁戊己庚辛"))
    shown = [th.Shown(k * 4.0 + d, k == 2) for k in range(8) for d in (0.5, 2.5)]   # 每句两条，第三句被画面切掉了
    got = th.passages(clauses, shown, 11, 1)
    assert {p.count for p in got} == {4} and [p.clauses for p in got] == [(0, 1), (3, 4), (4, 5), (5, 6), (6, 7)]


def test_a_passage_does_not_start_with_the_rest_of_a_broken_sentence():
    clauses = said("就是说我在学校食堂那种。", "场景能吃得下饭，",
                   "不是因为学校食堂有多好吃。", "我觉得还挺有意思的。", "一个人吃也挺好的。")
    got = read(th.passages(clauses, None, 11, 1), clauses)
    assert got and not any(x.startswith("场景") for x in got)


def test_a_line_is_halved_between_words():
    assert "一句话" in "|".join(th._spread(["就是用一句话来概括"], 2))
    assert th._spread(["我现在呢还有一个就是说很喜欢的人"], 2)[1].startswith("就是说")
    assert th._lines("然后呢，我现在也不避讳。", 11) == ["我现在也不避讳"]


def test_greetings_are_never_a_passage():
    clauses = said("大家好，这里是我的频道。", "我今天想说一件很小的事情。", "记得给我点个赞再走好不好。")
    assert read(th.passages(clauses, None, 11, 1), clauses) in ([clauses[1].text], [])


def caption(text: str, clipped: bool = False) -> th._Caption:
    return th._Caption(room(), None, 0.0, text, clipped=clipped)


def arranged(said: dict[int, list[th._Caption]], picks: list[list[int]], most: int) -> list[list[str]]:
    return [[c.text for c in x.captions] for x in th._arrange(picks, [[c for k in p for c in said[k]] for p in picks], most)]


def test_every_cell_has_the_same_number_of_whole_lines():
    said = {0: [caption("甲1"), caption("甲2")], 1: [caption("乙1"), caption("乙2")], 2: [caption("丙1")],
            3: [caption("丁1"), caption("丁2"), caption("丁3"), caption("丁4")]}
    assert sorted(arranged(said, [[3], [0, 1]], 2)) == [["丁1", "丁2", "丁3", "丁4"], ["甲1", "甲2", "乙1", "乙2"]]


def test_a_moment_with_cut_captions_gives_way_to_a_spare():
    said = {0: [caption("甲1", True), caption("甲2", True), caption("甲3")], 1: [], 3: [],
            2: [caption(f"乙{k}") for k in range(3)], 4: [caption(f"丙{k}") for k in range(3)]}
    assert arranged(said, [[0], [2], [4]], 2) == [["乙0", "乙1", "乙2"], ["丙0", "丙1", "丙2"]]
    fine = {k: [caption(f"{x}{j}") for j in range(3)] for k, x in ((5, "丁"), (6, "戊"), (7, "己"))}
    one_cut = {8: [caption("庚0", True), caption("庚1"), caption("庚2")]}
    assert len(arranged(fine | one_cut, [[8], [5], [6], [7]], 4)) == 3  # 好的够三格：缺字的不凑数
    assert arranged({0: said[0]}, [[0]], 2) == [["甲1", "甲2", "甲3"]]  # 没有别的可换才用


def test_shorter_cells_grow_to_the_same_height():
    where = [(100, 140), (100, 140), (100, 140)]
    grown = st.taller(where, 260)
    assert grown[0][1] + sum(b - a for a, b in grown[1:]) == 260 and all(b == 140 for _, b in grown)
    assert st.taller(where, 200) == where


def test_an_unreachable_model_is_said_out_loud(monkeypatch, tmp_path):
    class Gone:
        def chat(self, messages, **kw):
            raise LLMUnavailable("连不上")
    steps: list[str] = []
    monkeypatch.setattr(th, "lasting", lambda video, seconds: None)
    monkeypatch.setattr(th, "on_screen", lambda *a: [])
    monkeypatch.setattr(video_brief, "grab_size", lambda video: (720, 1280))
    found, note = video_brief.storyboard(tmp_path / "视频.mp4", [Segment(0, 5, "这一句话从头到尾说完了没有停。")], 60, Gone(),
                                         lambda **kw: steps.append(kw.get("step", "")),
                                         lambda k: None)
    assert found == [] and "连不上模型" in note and any("重点没做成" in x for x in steps)
    assert note in brief_text({"shots": [], "seconds": 60, "speech": True, "speech_ok": True, "note": note}, tmp_path)
