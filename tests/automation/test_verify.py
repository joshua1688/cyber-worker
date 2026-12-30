"""统一核对（级联）和打转守卫：有把握就定，拿不准才往下一层；来回变、原地转都认得出。"""
from types import SimpleNamespace as NS

import cv2
import numpy as np

from cyber_worker.automation.cycle_guard import CycleGuard
from cyber_worker.automation.verify import Verifier


def _pic(seed):
    return cv2.GaussianBlur(np.random.default_rng(seed).integers(0, 255, (120, 120, 3), np.uint8), (5, 5), 0)


def test_the_cascade_stops_at_the_first_layer_that_is_sure_and_asks_the_model_only_when_unsure():
    before, other = _pic(1), _pic(2)
    asked = []
    ask = lambda a, b: (asked.append(1), False)[1]  # noqa: E731
    sim = {"v": 0.2}
    see = NS(arrays=lambda ims: np.array([[1.0, 0.0], [sim["v"], (1 - sim["v"] ** 2) ** 0.5]]))
    v = Verifier(embedder=lambda: see, ask=ask)
    assert v.replaced(before, before.copy()).by == "template" and not asked      # 画面检测就定了
    assert v.replaced(before, other).outcome == "replaced" and not asked         # 以图搜图：完全不像
    sim["v"] = 0.8
    got = v.replaced(before, other)
    assert got.outcome == "replaced" and got.by == "model" and asked             # 中间拿不准：问模型
    assert Verifier().replaced(before, other).outcome == "replaced"              # 什么都没有：缩小比对找不到也定得了


def test_the_guard_sees_flip_flopping_and_going_round_in_place():
    g = CycleGuard()
    a, b = np.zeros((12, 12)), np.full((12, 12), 200.0)
    assert g.note("第 5 格", a) == "" and g.note("第 5 格", b) == ""
    assert "来回在变" in g.note("第 5 格", a)
    same = CycleGuard()
    assert same.note("点验证", "画面一") == "" and same.note("点验证", "画面一") == ""
    said = same.note("点验证", "画面一", "点「验证」")
    assert "原地打转" in said and "点「验证」" in said
    fresh = CycleGuard()
    assert all(fresh.note("第 2 格", np.full((12, 12), float(v))) == "" for v in (0, 60, 120, 180))  # 一直换新图不算
