"""calc 的 file：照表格文件筛选、分组、合计。"""
import pytest

from cyber_worker.automation import documents, table_query


@pytest.fixture
def flow(tmp_path):
    p = tmp_path / "流水.csv"
    p.write_text("12 月流水,,,\n日期,客户,类型,金额\n2026-12-01,青禾设计,收款,\"1,100.50\"\n2026-12-03,晨光文具,收款,200\n"
                 "2026-12-09,青禾设计,退款,-100\n2026-12-20,青禾设计,收款,¥300 元\n2026-12-21,青禾设计,收款,待定\n", "gb18030")
    return p


def test_filter_group_and_total(flow):
    got = table_query.query(flow, where=[{"col": "客户", "is": "青禾设计"}], by="类型", of="金额")
    assert "一共 5 行，客户 是「青禾设计」 的 4 行" in got
    assert "- 收款：3 行，金额合计 1400.5" in got and "有 1 行这一格不是数" in got
    assert "- 退款：1 行，金额合计 -100" in got and "全部：4 行，金额合计 1300.5" in got


def test_dates_and_numbers_compare(flow):
    got = table_query.query(flow, where=[{"col": "日期", "min": "2026-12-03", "max": "2026-12-09"}], of="金额")
    assert "的 2 行" in got and "合计 100" in got
    assert "的 1 行" in table_query.query(flow, where=[{"col": "金额", "min": "1000"}])


def test_top_rows_of_a_workbook(tmp_path):
    p = tmp_path / "成绩.xlsx"
    documents.write(p, rows=[["姓名", "数学"], ["甲", "88"], ["乙", "缺考"], ["丙", "95"], ["丁", "60"]])
    got = table_query.query(p, of="数学", top=2)
    assert got.splitlines()[-2:] == ["丙\t95", "甲\t88"]
    assert table_query.query(p, of="数学", top=-1).splitlines()[-1] == "丁\t60"


def test_a_wrong_column_says_which_there_are(flow):
    with pytest.raises(ValueError, match="列名有：日期、客户、类型、金额"):
        table_query.query(flow, of="价钱")
    with pytest.raises(ValueError, match="is、has"):
        table_query.query(flow, where=[{"col": "客户", "eq": "x"}])


@pytest.mark.parametrize(("text", "value"), [("¥1,234.00", 1234), ("-5", -5), ("(120.00)", -120), ("1.2万", 12000), ("3 元", 3),
                                             ("缺考", None), ("2026-12-01", None), ("12:30", None), ("", None)])
def test_numbers(text, value):
    assert table_query.number(text) == value


def test_rows_that_vanished_while_tidying_are_named(tmp_path):
    p = tmp_path / "通讯录.csv"
    p.write_text("姓名,电话\n张三,138 0000 1234\n"
                 "张三（同事）,+86 138-0000-1234\n李四,13900005678\n老周,13600003333\n老周,13600003333\n", "utf-8")
    assert table_query.left_out(p, [["姓名", "电话"], ["张三", "13800001234"], ["老周", "13600003333"]]) == ["李四 13900005678"]
    assert table_query.left_out(p, [["姓名", "电话"], ["张三", "13800001234"], ["李四", ""], ["老周", ""]]) == []
    assert table_query.left_out(p, [["名次"], ["李四"]]) == []  # 本来就只挑一两行：不提醒


def test_dates_written_in_different_ways_are_compared_as_dates():
    assert table_query._meets("2026/1/7", "min", "2026-01-01") and not table_query._meets("2026/1/7", "min", "2026-01-10")
    assert table_query._meets("2026年2月3日", "max", "2026/12/1") and table_query._meets("12/5", "max", "2026-12-10")
    assert table_query.day_of("13.5") == () and table_query.day_of("3-40") == ()


STOCK = "编号,现有,最低库存\nP1,2,39\nP2,50,30\nP3,0,32\nP4,30,30\nP5,缺,10\n"


def test_a_column_can_be_compared_with_another_and_worked_out(tmp_path):
    f = tmp_path / "备件.csv"
    f.write_text(STOCK, encoding="utf-8")
    assert "的 3 行" in table_query.query(f, where=[{"col": "现有", "max": "最低库存"}])  # P5 不是数，不算
    said = table_query.query(f, add="缺口=最低库存-现有", where=[{"col": "缺口", "min": "1"}], of="缺口", top=5)
    assert said.splitlines()[-2:] == ["P1\t2\t39\t37", "P3\t0\t32\t32"]
    with pytest.raises(ValueError, match="不是数，也不是列名"):
        table_query.query(f.with_name("备件.csv"), where=[{"col": "最低库存", "max": "安全线"}])
    with pytest.raises(ValueError, match="没有列名"):
        table_query.query(f, add="缺口=1+2")


def test_a_date_column_can_be_worked_out(tmp_path):
    f = tmp_path / "借书.csv"
    f.write_text("书名,借出日期\n甲,2026-11-21\n乙,2026年12月1日\n丙,没记\n", encoding="utf-8")
    said = table_query.query(f, add="到期=借出日期+30;超期=2026-12-31-到期")
    assert "甲\t2026-11-21\t2026-12-21\t10" in said and "乙\t2026年12月1日\t2026-12-31\t0" in said
    late = table_query.query(f, add="到期=借出日期+30;超期=2026-12-31-到期", where=[{"col": "超期", "min": "1"}])
    assert "甲" in late and "乙" not in late


def test_every_way_of_writing_a_date_counts_and_what_cannot_be_read_is_told(tmp_path):
    p = tmp_path / "记账.csv"
    p.write_text("日期,多少钱\n2026.12.19,1\n12月20日（周日）,2\n20261221,4\n"
                 "2026-12-22 周二,8\n月底,16\n2026.12.03,32\n", "utf-8")
    got = table_query.query(p, where=[{"col": "日期", "min": "2026-12-16"}], of="多少钱")
    assert "的 4 行" in got and "合计 15" in got and "有 1 行认不出" in got and "月底" in got
    assert table_query.day_of("12.5") == () and table_query.day_of("20269999") == ()
