"""认整体：先定是哪一个（大模型找框，好几个时标号挑），再按框抠轮廓；按轮廓算格子，只露一点也算。"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from cyber_worker.automation.agent.tools.whole import whole_of
from cyber_worker.automation.vision.segment import cells_of
from cyber_worker.engine.ports.segment import SegmentUnavailable, Whole

W = 400
CELLS = [(c * 100, r * 100, c * 100 + 100, r * 100 + 100) for r in range(4) for c in range(4)]


def test_cells_count_a_sliver_but_not_a_speck():
    m = np.zeros((W, W), bool)
    m[0:100, 0:100] = True
    m[0:10, 100:102] = True              # 进第 2 格只有 20 像素：0.2%，不算
    assert cells_of(m, CELLS) == [1]
    m[0:20, 100:102] = True              # 40 像素：0.4%，只露一点也算
    assert cells_of(m, CELLS) == [1, 2]


class FakeSeg:
    def __init__(self, fail=False):
        self.fail, self.boxes = fail, []

    def segment(self, image, box):
        if self.fail:
            raise SegmentUnavailable("没下")
        self.boxes.append(box)
        m = np.zeros(image.shape[:2], bool)
        m[int(box[1]):int(box[3]), int(box[0]):int(box[2])] = True
        return Whole(m, 0.9)


def _rt(boxes, scores=None, seg=None):
    asked = []

    def rank(png, what, want, n):
        asked.append(want)
        return scores or {}
    return SimpleNamespace(segmenter=seg or FakeSeg(), locate_all=lambda png, what: boxes, rank_marks=rank), asked


def test_one_candidate_is_segmented_with_a_slightly_wider_box():
    rt, asked = _rt([(0.25, 0.25, 0.75, 0.75)])
    mask = whole_of(rt, np.zeros((W, W, 3), np.uint8), "树", "要的那个")
    assert asked == [] and rt.segmenter.boxes == [(90.0, 90.0, 310.0, 310.0)]
    assert mask is not None and mask[95, 95] and not mask[50, 50]


def test_several_candidates_take_the_one_the_model_ranks_first():
    rt, asked = _rt([(0.0, 0.0, 0.1, 0.1), (0.5, 0.5, 0.9, 0.9)], {1: 0.05, 2: 0.95})
    whole_of(rt, np.zeros((W, W, 3), np.uint8), "车", "题目要的那个")
    assert len(asked) == 1 and asked[0].startswith("题目要的那个")
    assert rt.segmenter.boxes[0][0] > 190


def test_nothing_found_or_no_model_falls_back():
    img = np.zeros((W, W, 3), np.uint8)
    assert whole_of(_rt([])[0], img, "树", "x") is None
    assert whole_of(_rt([(0.1, 0.1, 0.5, 0.5)], seg=FakeSeg(fail=True))[0], img, "树", "x") is None
    assert whole_of(SimpleNamespace(segmenter=None, locate_all=None), img, "树", "x") is None


def test_hold_point_is_inside_a_ring_not_its_empty_centre():
    from cyber_worker.automation.agent.tools.whole import hold_point
    from cyber_worker.automation.vision.segment import bounds

    class Ring(FakeSeg):
        def segment(self, image, box):
            yy, xx = np.ogrid[:W, :W]
            r = np.hypot(yy - 200, xx - 200)
            return Whole((r > 60) & (r < 90), 0.9)
    rt = SimpleNamespace(segmenter=Ring())
    x, y = hold_point(rt, np.zeros((W, W, 3), np.uint8), (110, 110, 290, 290))
    assert 60 < np.hypot(x - 200, y - 200) < 90
    assert bounds(Ring().segment(None, None).mask) == (111.0, 111.0, 290.0, 290.0)


def test_tight_box_only_when_it_agrees_with_the_looked_box():
    from cyber_worker.automation.agent.tools.whole import tight_box
    img = np.zeros((W, W, 3), np.uint8)
    rt = SimpleNamespace(segmenter=FakeSeg())
    got = tight_box(rt, img, (100, 100, 300, 300))  # 抠出放宽后的框：和原框重合够多
    assert got is not None and got[0] < 100

    class Tiny(FakeSeg):
        def segment(self, image, box):
            m = np.zeros(image.shape[:2], bool)
            m[190:210, 190:210] = True
            return Whole(m, 0.9)
    assert tight_box(SimpleNamespace(segmenter=Tiny()), img, (100, 100, 300, 300)) is None


def test_count_sorts_row_by_row_and_handles_no_model():
    from cyber_worker.automation.agent.tools.whole import count

    class Many(FakeSeg):
        def find_all(self, image, phrase):
            out = []
            for x, y in ((300, 20), (20, 22), (160, 200)):
                m = np.zeros(image.shape[:2], bool)
                m[y:y + 30, x:x + 30] = True
                out.append(Whole(m, 0.8))
            return out
    boxes = count(SimpleNamespace(segmenter=Many()), np.zeros((W, W, 3), np.uint8), "apple")
    assert [b[0] for b in boxes] == [20, 300, 160]
    assert count(SimpleNamespace(segmenter=None), np.zeros((W, W, 3), np.uint8), "apple") is None


def test_ready_asks_once_when_the_model_is_missing():
    from cyber_worker.automation.agent.tools.whole import ready
    asked = []
    shelf = SimpleNamespace(missing=lambda keys: ["sam3"])
    rt = SimpleNamespace(segmenter=FakeSeg(), models=shelf,
                         _need_models=lambda run, keys, what, without: asked.append(keys) or False)
    assert ready(rt, object()) is False and asked == [("sam3",)]
    rt.models = SimpleNamespace(missing=lambda keys: [])
    assert ready(rt, object()) is True and len(asked) == 1


def test_count_look_needs_an_english_phrase():
    import pytest

    from cyber_worker.engine.planner.checks import RULES
    from cyber_worker.engine.planner.situation import Rejected
    with pytest.raises(Rejected):
        RULES["count_look"]("count_look", {"look": "苹果", "en": "苹果"}, None)
    assert RULES["count_look"]("count_look", {"look": "苹果", "en": " apple "}, None)["en"] == ["apple"]
    got = RULES["count_look"]("count_look", {"look": "砖", "en": ["brick", " colored block", "brick", "tile", "x"]}, None)
    assert got["en"] == ["brick", "colored block", "tile"]  # 去重，最多 3 个
    with pytest.raises(Rejected):
        RULES["count_look"]("count_look", {"look": "砖", "en": ["brick", "砖块"]}, None)


def _count_runner(found_by: dict):
    """假的分割模型：phrase → 认出来的框（像素）。"""
    from cyber_worker.automation.live import LiveRunner

    class ByWord(FakeSeg):
        def find_all(self, image, phrase):
            out = []
            for x0, y0, x1, y1 in found_by.get(phrase, []):
                m = np.zeros(image.shape[:2], bool)
                m[y0:y1, x0:x1] = True
                out.append(Whole(m, 0.8))
            return out
    r = LiveRunner(None, sleep=lambda s: None)
    r.segmenter = ByWord()
    driver = SimpleNamespace(capture=lambda: np.zeros((W, W, 3), np.uint8))
    return r, driver


def test_count_look_tries_each_phrase_and_says_which_one_counted():
    from cyber_worker.automation.live import Run
    bricks = [(20 + 60 * i, 20, 70 + 60 * i, 36) for i in range(5)]
    r, driver = _count_runner({"colored block": bricks})
    ask = SimpleNamespace(args={"look": "砖", "en": ["brick", "colored block"]}, think="")
    said = r._count_look(Run("r", "数砖"), ask, driver)
    assert "一共 5 个" in said and "用 colored block 数的" in said and "大小" not in said, said
    r, driver = _count_runner({})
    said = r._count_look(Run("r", "数砖"), SimpleNamespace(args={"look": "砖", "en": ["brick", "tile"]}, think=""), driver)
    assert "试了 brick、tile" in said and "不要用 zoom" in said, said


def test_count_look_points_out_one_that_is_a_different_size():
    from cyber_worker.automation.live import Run
    bricks = [(20 + 60 * i, 20, 70 + 60 * i, 36) for i in range(5)]
    paddle = (100, 180, 190, 190)  # 挡板：比砖宽得多、扁一些
    r, driver = _count_runner({"block": [*bricks, paddle]})
    said = r._count_look(Run("r", "数砖"), SimpleNamespace(args={"look": "砖", "en": ["block"]}, think=""), driver)
    assert "一共 6 个" in said and "6 号的大小和别的明显不一样" in said and "不算就是 5 个" in said, said


def test_a_count_that_worked_counts_as_having_looked_this_time():
    """数过这次的画面就不是「还没操作过、画面是上次留下的」：交差不再被打回一次。"""
    from cyber_worker.automation.agent import registry
    from cyber_worker.automation.agent.tools import whole  # noqa: F401 —— 登记 count_look
    for said, acted in (("数「砖」：一共 5 个", True), ("数「砖」：试了 brick，没认出来", False)):
        c = SimpleNamespace(done=[], acted=False, run=None, d=None, driver=None)
        registry.get("count_look").run(SimpleNamespace(_count_look=lambda *a, s=said: s), c)
        assert c.acted is acted and c.done == [said]
