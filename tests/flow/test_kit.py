"""给模型用的工具：只测算得对不对。"""

import pytest

from cyber_worker.flow import kit

SNAKE = ["第0行： 口 口 口 口", "第1行： 口 墙 墙 口", "第2行： 头 身 口 果"]


def test_a_grid_is_read_from_rows_with_or_without_spaces():
    assert kit.parse_grid(SNAKE)[2] == ["头", "身", "口", "果"]
    assert kit.parse_grid(["第0行 口头果 第1行 口口口"]) == [["口", "头", "果"], ["口", "口", "口"]]
    assert kit.parse_grid(["没有地图"]) == []


def test_route_goes_around_walls_and_the_body():
    grid = kit.parse_grid(SNAKE)
    assert kit.route(grid, "头", "果", ["墙", "身"]) == ["Up", "Up", "Right", "Right", "Right", "Down", "Down"]
    assert kit.route(grid, "头", "果", ["墙", "身", "口"]) is None


@pytest.mark.parametrize(("args", "want"), [
    ({"expr": "12+3+8+1+15+6+2+9"}, "56"), ({"expr": "12×8"}, "96"), ({"expr": "(1+2)/4"}, "0.75"),
    ({"numbers": ["89", "1,203", 50], "op": "min"}, "50"), ({"numbers": [1, 2], "op": "sum"}, "3")])
def test_calc(args, want):
    assert kit.calc(**args) == want


def test_calc_runs_nothing_but_arithmetic():
    with pytest.raises(ValueError):
        kit.calc("__import__('os').system('ls')")
