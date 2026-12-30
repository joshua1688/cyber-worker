
"""按一样东西挑格子（click_look look + all）：只挑它是主角的格子，只在背景里露一点的不选、照实说。"""
import numpy as np
import pytest


def test_a_thing_only_in_the_background_of_a_cell_is_not_selected():
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner, Run
    rng = np.random.default_rng(5)
    screen = np.full((600, 800, 3), 255, np.uint8)
    for r in range(3):
        for c in range(3):
            screen[100 + r * 130:224 + r * 130, 100 + c * 130:224 + c * 130] = rng.integers(30, 220, (124, 124, 3), np.uint8)
    clicks = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=lambda: screen,
                elements=lambda: [("e1", "验证")], click_at=lambda x, y: clicks.append((round(x), round(y))),
                rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (100 / 800, 100 / 600, 490 / 800, 490 / 600)
    r.locate_all = lambda *a: []
    r.pick_cells = lambda *a, **k: [4, 7]  # 按「哪怕一部分」挑会选上第 7 格：不该用到
    r.pick_main = lambda png, what, n, skip=(): ([4], [7])  # 第 4 格主角是小汽车，第 7 格只在背景里有一辆
    said = r._click_look(Run("r1", "选图"), NS(tool="click_look", args={"look": "红色小汽车", "all": True}, think=""),
                         driver, (0.0, 0.0, 1920.0, 1080.0))
    assert clicks == [(100 + 62, 100 + 130 + 62)], clicks  # 只点了第 4 格
    assert "只算它是主角的格子" in said and "第 7 格背景里也有一点" in said, said


def test_a_whole_question_still_counts_any_part():
    """把题目原文交过来（task）：照旧按「哪怕一部分」挑（选出所有有红绿灯的格子，大图切成的格子边上露一截也算）。"""
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner, Run
    rng = np.random.default_rng(6)
    screen = np.full((600, 800, 3), 255, np.uint8)
    for r in range(3):
        for c in range(3):
            screen[100 + r * 130:224 + r * 130, 100 + c * 130:224 + c * 130] = rng.integers(30, 220, (124, 124, 3), np.uint8)
    used = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=lambda: screen,
                elements=lambda: [("e1", "验证")], click_at=lambda x, y: None, rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (100 / 800, 100 / 600, 490 / 800, 490 / 600)
    r.locate_all = lambda *a: []
    r.pick_cells = lambda png, what, n, only=(), skip=(): (used.append("cells"), [])[1]
    r.pick_main = lambda *a, **k: (used.append("main"), ([], []))[1]
    r.solve = lambda *a: []
    r._click_look(Run("r1", "选图"), NS(tool="click_look", args={"task": "请选择所有有红绿灯的图片"}, think=""),
                  driver, (0.0, 0.0, 1920.0, 1080.0))
    assert used == ["cells"]


@pytest.fixture(autouse=True)
def _steady_hand(monkeypatch):
    """这些测试看的是点没点对地方：落点不散开。"""
    from helpers import Steady

    from cyber_worker.automation.agent.tools import screen
    monkeypatch.setattr(screen.ScreenTools, "_hand_rng", Steady(0))
