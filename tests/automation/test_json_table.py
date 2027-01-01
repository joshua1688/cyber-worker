"""json 记录摊成表：读得短，程序照着算。"""
import json

from cyber_worker.automation import json_table, table_query

ORDERS = {"版本": 2, "订单": [
    {"id": "A1", "total": 30.5, "state": "完成", "buyer": {"city": "杭州"}, "items": [
        {"name": "杯子", "qty": 2, "price": 10.0}, {"name": "勺子", "qty": 1, "price": 10.5}]},
    {"id": "A2", "total": 99.0, "state": "已退款", "items": [{"name": "杯子", "qty": 1, "price": 99.0}]},
    {"id": "A3", "total": 5.0, "state": "完成", "items": [{"name": "勺子", "qty": 1, "price": 5.0}], "tags": ["快", "好"]}]}


def _file(tmp_path, value, name="a.json"):
    p = tmp_path / name
    p.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), "utf-8")
    return p


def test_nested_records_become_one_row_each_and_totals_do_not_repeat(tmp_path):
    head, *rows = json_table.tables(_file(tmp_path, ORDERS))["订单"]
    assert head[:4] == ["id", "total", "state", "buyer.city"] and "items.price" in head
    assert [r[0] for r in rows] == ["A1", "A1", "A2", "A3"] and [r[1] for r in rows] == ["30.5", "", "99.0", "5.0"]
    assert "快、好" in rows[-1]


def test_the_calculator_reads_records(tmp_path):
    said = table_query.query(_file(tmp_path, ORDERS), where=[{"col": "state", "not": "已退款"}], by="items.name",
                             of="金额", add="金额=items.qty*items.price")
    assert "杯子" in said and "20" in said and "15.5" in said and "99" not in said


def test_settings_and_broken_files_stay_text(tmp_path):
    for value in ({"theme": "dark", "list": [1, 2, 3]}, {"a": [{"x": 1}]}, "{坏的"):
        assert json_table.lines_of(_file(tmp_path, value)) == []
    lines = "\n".join(json.dumps({"day": i, "n": i * 2}) for i in range(4))
    assert len(json_table.lines_of(_file(tmp_path, lines, "a.jsonl"))) == 6


def test_the_top_few_also_come_added_up_per_item(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("单号,商品,件数,单价\nA1,杯子,1,60\nA2,锅,1,100\nA3,杯子,2,45\nA4,锅,1,20\nA5,杯子,1,10\n", "utf-8")
    said = table_query.query(p, add="金额=件数*单价", top=1)
    assert "A2\t锅\t1\t100\t100" in said and "A3" not in said.split("同一个")[0]
    assert "同一个「商品」的加在一起，金额最多的：杯子 160（3 行）、锅 120（2 行）" in said
    assert "同一个" not in table_query.query(p, by="商品", of="单价", top=1)
    assert "同一个" not in table_query.query(p, of="单价", where=[{"col": "商品", "is": "锅"}], top=1)
