"""给模型用的工具：只测算得对不对。"""

import datetime

import pytest

from cyber_worker.automation import date_math, kit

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
    ({"expr": "720*((1.0025^180-1)/0.0025)"}, "163420.34"), ({"expr": "2**10"}, "1024"),
    ({"expr": "1,307+1"}, "1308"), ({"expr": "9000×8%"}, "720"),
    ({"numbers": ["89", "1,203", 50], "op": "min"}, "50"), ({"numbers": [1, 2], "op": "sum"}, "3")])
def test_calc(args, want):
    assert kit.calc(**args) == want


def test_calc_runs_nothing_but_arithmetic():
    with pytest.raises(ValueError):
        kit.calc("__import__('os').system('ls')")


@pytest.mark.parametrize("expr", ["9^9^9", "2**100000", "(-8)^0.5", "0^(-1)"])
def test_a_power_too_big_or_impossible_only_fails_its_own_line(expr):
    got = kit.calc_all([{"name": "坏的", "expr": expr}, {"name": "好的", "expr": "1+1"}])
    assert "算不了" in got.splitlines()[0] and got.endswith("好的：1+1 = 2")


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


def test_top_compares_numbers_written_in_different_ways():
    items = [{"name": "种番茄", "value": "8200"}, {"name": "拍月亮", "value": "♥ 1.2万"}, {"name": "收音机", "value": "21.4 万"},
             {"name": "小狗", "value": "66,000"}, {"name": "猫", "value": "4w5"}]
    got = kit.top(items, 4).splitlines()
    assert [x.split("（")[0] for x in got[:4]] == ["1. 收音机", "2. 小狗", "3. 猫", "4. 拍月亮"]
    assert "没排进来的第一个：种番茄" in got[4]
    with pytest.raises(ValueError):
        kit.top([{"name": "a", "value": "很多"}])


def test_a_chain_of_sums_is_worked_out_in_one_go():
    got = kit.calc_all([{"name": "基础", "expr": "8000*2"}, {"name": "基础合计", "expr": "基础+500"},
                        {"name": "坏的", "expr": "没有的数+1"}, {"name": "总数", "expr": "基础合计/2+基础"}]).splitlines()
    assert got[0].endswith("= 16000") and got[1].endswith("= 16500") and "算不了" in got[2] and got[3].endswith("= 24250")
    assert kit.calc("1234567.5*1") == "1234567.50"  # 大数不写成 1.23e+06


def test_money_pushed_many_years_ahead_is_marked():
    from cyber_worker.automation import kit
    assert "23 年" in kit.far_money(["8433 * 1.05^23", "100 * 2"])
    assert "20 年" in kit.far_money(["8433 * (1 + 0.05)**20"])
    assert not kit.far_money(["100 * 1.03^2", "2^30", "(1.035^5 - 1) / 0.035", "11.05^12"])


@pytest.mark.parametrize(("expr", "want"), [
    ("3050*(1-(1+x)^(-36))/x = 100000", 0.00514346),  # 每期还多少 → 月利率
    ("x × 85% = 170", 200), ("5000 + 300×x = 500x×2", None), ("1200 = 80*x - 400", 20),
])
def test_calc_solves_for_one_unknown(expr, want):
    if want is None:
        with pytest.raises(SyntaxError):  # 500x 没写乘号：说算不了，不猜
            kit.calc(expr)
        return
    assert float(kit.calc(expr)) == pytest.approx(want, rel=1e-4)


def test_calc_tells_all_solutions_and_when_there_is_none():
    assert kit.calc("x^2 + 6 = 5*x") == "2 或 3"
    for expr in ("x + 5 = 3", "1/x = 0", "1 + x"):
        with pytest.raises(ValueError):
            kit.calc(expr)


def test_a_solved_number_can_be_used_by_the_next_line():
    got = kit.calc_all([{"name": "月利率", "expr": "3050*(1-(1+x)^(-36))/x = 100000"}, {"name": "年利率", "expr": "月利率*12"}])
    assert "解出 x = 0.00514346" in got and got.endswith("= 0.0617215")


def test_calc_works_out_dates():
    assert kit.calc("2026-12-01 + 30") == "2026-12-31"
    assert kit.calc("2026年12月31日 - 2026-12-01") == "30"
    assert kit.calc("2027-01-31 + 1个月") == "2027-02-28"
    assert kit.calc("2026-03-01 - 1 年") == "2025-03-01"
    assert kit.calc("(2027-01-10 - 2026-12-31) * 0.2") == "2"
    assert kit.calc("2026/12/1") == "168.833", "没写成日期的样子，照旧是除法"
    got = kit.calc_all([{"name": "到期", "expr": "2026-12-01 + 30"}, {"name": "超期", "expr": "2027-01-03 - 到期"}])
    assert "2026-12-31（周四" in got and got.endswith("= 3")
    for wrong in ("2026-12-01 * 2", "2026-12-01 + 2026-12-02", "2026-02-30 + 1"):
        with pytest.raises(ValueError):
            kit.calc(wrong)


def test_a_date_says_how_far_it_is():
    today = datetime.date(2026, 12, 31)
    assert date_math.described("2026-12-31", today) == "2026-12-31（周四，就是今天）"
    assert date_math.described("2027-01-03", today) == "2027-01-03（周日，还有 3 天）"
    assert date_math.described("2026-12-21", today) == "2026-12-21（周一，过了 10 天）"
    assert date_math.described("42", today) == "42"


def test_only_days_nobody_wrote_are_called_unseen():
    day = datetime.date(2026, 12, 31)
    assert date_math.unseen(["2026-12-31 - 2026-12-21"], "小王子\t2026-11-21", day) == ["2026-12-21"]
    for seen in ("12月21日到期", "2026/12/21", "12-21 借的"):
        assert date_math.unseen(["今天 - 2026-12-21"], seen, day) == []
    assert date_math.unseen(["2027-01-01 - 今天", "4030.18 / 2"], "", day) == []
