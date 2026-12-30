"""滑块拼图：试挪时认出拼图块挪了多少（followed）、松手后整块换了新题不算弹回（redrawn）、有缺口的不许用 sweep_look。"""
import numpy as np
import pytest

from cyber_worker.automation.agent.tools.look_image import bounced, followed, redrawn
from cyber_worker.engine.planner.checks import check
from cyber_worker.engine.planner.situation import Rejected, Situation


def _board(piece_x: int, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = rng.integers(60, 200, (200, 400, 3), dtype=np.uint8)
    img[80:120, piece_x:piece_x + 40] = (240, 240, 240)
    img[90:110, piece_x + 10:piece_x + 30] = (20, 20, 200)
    return img


def test_the_piece_is_followed_by_its_look_when_change_boxes_say_nothing():
    before, after = _board(20), _board(20)
    after[80:120, 20:60] = before[80:120, 100:140]  # 原处露出背景
    after[80:120, 44:84] = before[80:120, 20:60]  # 拼图块右移 24 像素
    got = followed(before, after, (20, 80, 60, 120), 2.0)
    assert got is not None and abs(got[0][0] - 12) <= 1 and abs(got[0][1]) <= 1  # 点 = 像素 / 2
    assert followed(before, before.copy(), (20, 80, 60, 120), 2.0) is None  # 没挪


def test_a_new_puzzle_after_letting_go_is_not_a_bounce():
    before = _board(20, 1)
    new = _board(20, 2)  # 换了一道新题：拼图块还在起点，背景整个换了
    new[80:120, 20:60] = before[80:120, 20:60]
    box, goal = (20, 80, 60, 120), (250, 80, 290, 120)
    assert bounced(before, new, box)  # 只看原处会以为弹回
    assert redrawn(before, new, box, goal)
    assert not redrawn(before, before.copy(), box, goal)


def test_sweep_look_is_refused_for_a_gap_to_fill():
    s = Situation(task="过这一关")
    args = {"look": "滑块", "to_look": "滑轨最右端", "watch": "拼图块和缺口", "want": "拼图块嵌入缺口"}
    with pytest.raises(Rejected, match="drag_look"):
        check({"tool": "sweep_look", "args": args}, s)
    check({"tool": "sweep_look", "args": {**args, "watch": "图片", "want": "图片转正"}}, s)  # 调样子的照常
