"""click_look 在格子画面里按格子点：写明格子号就点那几格；按东西圈出的框跨了好几格就按格子挑。"""
from types import SimpleNamespace as NS

import numpy as np
import pytest

CELL, GAP, LEFT = 124, 6, 100


def _grid():
    rng = np.random.default_rng(7)
    screen = np.full((600, 800, 3), 255, np.uint8)
    for r in range(3):
        for c in range(3):
            y, x = LEFT + r * (CELL + GAP), LEFT + c * (CELL + GAP)
            screen[y:y + CELL, x:x + CELL] = rng.integers(30, 220, (CELL, CELL, 3), np.uint8)
    return screen


def _centre(n):
    r, c = divmod(n - 1, 3)
    return (LEFT + c * (CELL + GAP) + CELL // 2, LEFT + r * (CELL + GAP) + CELL // 2)


def _runner(screen, clicks):
    from cyber_worker.automation.live import LiveRunner
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=lambda: screen,
                elements=lambda: [("e1", "验证")], click_at=lambda x, y: clicks.append((round(x), round(y))),
                rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (LEFT / 800, LEFT / 600, 490 / 800, 490 / 600)
    return r, driver


def _click(r, driver, args):
    from cyber_worker.automation.live import Run
    return r._click_look(Run("r1", "选图"), NS(tool="click_look", args=args, think=""), driver,
                         (0.0, 0.0, 1920.0, 1080.0))


def test_cells_given_by_number_are_clicked_without_looking_for_the_thing():
    clicks: list = []
    r, driver = _runner(_grid(), clicks)
    r.locate_all = lambda *a: pytest.fail("写明了格子号，不该再按东西找")
    r.pick_cells = lambda *a, **k: pytest.fail("写明了格子号，不该再问模型")
    said = _click(r, driver, {"look": "图片格子", "cells": [2, 6]})
    assert [(x // 10, y // 10) for x, y in clicks] == [(c[0] // 10, c[1] // 10) for c in (_centre(2), _centre(6))]
    assert "选了第 2、6 格" in said and "选完了" not in said, said


def test_row_and_column_written_in_look_count_as_cell_numbers():
    clicks: list = []
    r, driver = _runner(_grid(), clicks)
    r.locate_all = lambda *a: pytest.fail("不该按东西找")
    r.pick_cells = lambda *a, **k: pytest.fail("不该问模型")
    _click(r, driver, {"look": "第3行第2列（狗头左半）"})
    assert clicks == [_centre(8)], clicks


def test_a_thing_spanning_cells_is_picked_by_cell():
    clicks: list = []
    r, driver = _runner(_grid(), clicks)
    # 圈出的框盖住第 5、6 格（一只狗跨两格），中心落在两格中间的缝上
    r.locate_all = lambda *a: [(0.3, 0.3, 0.95, 0.65)]
    asked = []
    r.pick_cells = lambda png, what, n, only=(), skip=(): (asked.append(what), [5, 6])[1]
    said = _click(r, driver, {"look": "狗"})
    assert asked == ["狗"] and clicks == [_centre(5), _centre(6)], clicks
    assert "按格子判断「狗」" in said


def test_a_thing_inside_one_cell_is_clicked_as_before():
    clicks: list = []
    r, driver = _runner(_grid(), clicks)
    r.locate_all = lambda *a: [(0.4, 0.4, 0.6, 0.6)]  # 只在中间那格里
    r.pick_cells = lambda *a, **k: pytest.fail("没跨格，不该按格子挑")
    _click(r, driver, {"look": "红色按钮"})
    assert len(clicks) == 1


def test_a_button_touching_a_row_of_cards_is_clicked_where_it_was_found(monkeypatch):
    """一排手牌也会被认成一排格子：压到牌上的按钮不改按格子挑（实测 17 张牌被挨个点了一遍）。"""
    from cyber_worker.automation.agent.tools import click_look
    clicks: list = []
    r, driver = _runner(_grid(), clicks)
    row = [(float(i * 40), 300.0, float(i * 40 + 36), 420.0) for i in range(10)]  # 一排十张「牌」
    monkeypatch.setattr(click_look, "find_tiles", lambda part: row)
    r.locate_all = lambda *a: [(0.05, 0.5, 0.25, 0.9)]  # 按钮的框压到了好几张牌
    r.pick_cells = lambda *a, **k: pytest.fail("一排不是格子题，不该按格子挑")
    _click(r, driver, {"look": "3分"})
    assert len(clicks) == 1


def test_picking_most_of_the_grid_for_one_thing_is_not_trusted():
    clicks: list = []
    r, driver = _runner(_grid(), clicks)
    r.locate_all = lambda *a: [(0.3, 0.3, 0.95, 0.65)]
    r.pick_cells = lambda *a, **k: [1, 2, 3, 4, 5, 6, 7]
    _click(r, driver, {"look": "狗"})
    assert len(clicks) == 1  # 照找到的位置点一下


def test_grid_shape_helpers():
    from cyber_worker.automation.agent.tools.grid_pick import inside_share, rows
    cells = [(0, 0, 10, 10), (12, 0, 22, 10), (0, 12, 10, 22), (12, 12, 22, 22)]
    assert rows(cells) == 2 and rows(cells[:2]) == 1
    assert inside_share((0.0, 0.0, 0.5, 0.5), cells, (44, 44)) == 1.0
    assert inside_share((0.5, 0.5, 1.0, 1.0), cells, (44, 44)) < 0.1


def test_cell_numbers_from_words():
    from cyber_worker.automation.agent.tools.grid_pick import numbers
    cells = [(c * 10, r * 10, c * 10 + 9, r * 10 + 9) for r in range(4) for c in range(4)]
    assert numbers(None, "第3行第2列、第4行第3列", cells) == [10, 15]
    assert numbers(None, "第 7 格", cells) == [7]
    assert numbers([1, 99, 2], "", cells) == [1, 2]
    assert numbers(None, "狗的右半边", cells) == []


@pytest.fixture(autouse=True)
def _steady_hand(monkeypatch):
    from helpers import Steady

    from cyber_worker.automation.agent.tools import screen
    monkeypatch.setattr(screen.ScreenTools, "_hand_rng", Steady(0))
