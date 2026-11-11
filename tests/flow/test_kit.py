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


def test_a_plain_character_map_is_a_grid_too():
    """没写「第 N 行」的地图：一行行一样长的字符。读出来换行变成了空格，照样认。"""
    grid = kit.parse_grid(["方向键走。# 墙，我 你", "##### #我.G# #.#.# #K..# #####"])
    assert len(grid) == 5 and grid[1] == list("#我.G#")
    assert kit.route(grid, "我", "K", ["#"]) == ["Down", "Down"]
    assert kit.parse_grid(["张三 李四 王五"]) == []  # 几个一样长的词不是地图


def test_a_map_read_one_row_per_piece_of_text_is_a_grid_too():
    grid = kit.parse_grid(["还没钥匙，走了 0 步", "#####", "#我.G#", "#.#.#", "#K..#", "#####", "方向键走"])
    assert len(grid) == 5 and kit.route(grid, "我", "G", ["#"]) == ["Right", "Right"]
    rows = ["#####", "#我.G#", "#####"]
    assert len(kit.parse_grid(r for r in rows)) == 3  # 画面上的字是一遍过的生成器，也要认得出
