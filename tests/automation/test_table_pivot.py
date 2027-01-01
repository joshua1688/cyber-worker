"""行 × 列的汇总表由程序照文件算；模型心算出来的数认得出。"""
import csv

import pytest

from cyber_worker.automation import table_pivot as pivot

ROWS = [("日期", "类别", "金额"), ("2026-01-05", "吃饭", "10.5"), ("2026-01-20", "吃饭", "20"), ("2026-02-03", "吃饭", "5"),
        ("2026-02-09", "房租", "3000"), ("2026-11-30", "房租", "3000"), ("以后再说", "房租", "7")]


@pytest.fixture
def book(tmp_path):
    p = tmp_path / "账.csv"
    with p.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(ROWS)
    return p


def test_a_grid_by_kind_and_month(book):
    got = pivot.grid(book, by="类别", across="日期:月", of="金额")
    assert got == [["类别", "1月", "2月", "11月", "以后再说（不是日期）", "合计"], ["房租", "0", "3000", "3000", "7", "6007"],
                   ["吃饭", "30.5", "5", "0", "0", "35.5"], ["合计", "30.5", "3005", "3000", "7", "6042.5"]]


def test_dates_are_put_together_and_kept_in_order(book):
    where = [{"col": "日期", "min": "2026-01-01"}, {"col": "日期", "max": "2026-12-31"}]
    got = pivot.grid(book, by="日期:季度", of="金额", where=where)
    assert [r[0] for r in got] == ["季度", "2026-1季度", "2026-4季度", "合计"]
    assert pivot.grid(book, by="类别")[1] == ["吃饭", "3"]  # 不写 of 就数行数
    with pytest.raises(ValueError, match="只能写"):
        pivot.grid(book, by="日期:世纪")


def test_numbers_worked_out_in_the_head_are_found(book):
    rows = [["类别", "1月", "2月"], ["吃饭", "31.2", "5"], ["房租", "2998.4", "3000"], ["合计", "3029.6", "3005"]]
    assert pivot.made_up(rows, [book], "") == ["31.2", "2998.4", "3029.6", "3005"]
    assert pivot.made_up(rows, [book], "算好了：31.2、2,998.4、3029.6") == []  # 有来历的够多，剩一个不拦
    assert pivot.made_up([["序号", "金额"], ["1", "10.5"], ["2", "20"]], [book], "") == []


def test_several_columns_are_summed_side_by_side(tmp_path):
    p = tmp_path / "跑步.csv"
    p.write_text("日期,公里,用时\n2026-10-01,5,30\n2026-10-09,3,20\n2026-11-02,4,22\n", "utf-8")
    assert pivot.grid(p, by="日期:月", of="公里、用时") == [["月", "公里", "用时"], ["10月", "8", "50"], ["11月", "4", "22"],
                                                    ["合计", "12", "72"]]


def test_the_share_of_each_group_is_given():
    assert pivot.shares([["类别", "合计"], ["房租", "300"], ["吃饭", "100"], ["合计", "400"]]) == "占合计：房租 75.0%、吃饭 25.0%"
    assert pivot.shares([["类别", "合计"], ["退款", "-3"], ["吃饭", "100"], ["合计", "97"]]) == ""
