"""表格里的数要和计算工具算出来的一样。"""
from cyber_worker.engine.voice.calc_match import flaw, wrong_cells

DONE = ["算好了：\n基础养老金_12年：7496 * 0.8 * 0.12 = 719.616\n基础养老金_18年：7496 * 0.8 * 0.18 = 1079.42\n"
        "总利息：1725945 - 1200000 = 525945\n利率_首套：0.031 = 0.031\n用的条件：\n甲 = 1"]


def table(value, row="**交18年（刚好够）**"):
    return f"| 方案 | 年限 | 基础养老金 |\n|---|---|---|\n| {row} | 18年 | **{value}** |"


def test_a_cell_that_differs_from_the_worked_out_figure_is_named():
    assert "1079.42" in wrong_cells(table("809.6"), DONE)[0]
    assert "同样的名字再 calc" in flaw(table("809.6"), DONE)[0]


def test_rounded_or_recalculated_figures_pass():
    assert not wrong_cells(table("1,079 元"), DONE) and not wrong_cells(table("约 0.11 万"), DONE)
    again = [*DONE, "算好了：\n基础养老金_18年：4498 * 0.18 = 809.64"]
    assert flaw(table("809.6"), again) is None


def test_other_rows_and_words_are_left_alone():
    assert not wrong_cells(table("500", "交2年"), DONE) and not wrong_cells(table("没查到"), DONE)
    assert not wrong_cells(table("809.6"), ["搜索：18年 基础养老金"])


def test_a_rate_may_be_written_as_a_percentage():
    answer = "| 项目 | 利率 |\n|---|---|\n| 首套 | {} |"
    assert not wrong_cells(answer.format("3.1%"), DONE) and wrong_cells(answer.format("3.6%"), DONE)
