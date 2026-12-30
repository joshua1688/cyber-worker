"""网页里的一行还是一行：源码换行只算空格，表格一行合成一行，从中间摘段时带上表头。"""
from cyber_worker.engine import passages
from cyber_worker.infra.web.lookup import page_text


def text(body):
    return page_text(f"<html><title>t</title><body>{body}</body></html>")[1]


def test_a_table_row_stays_on_one_line():
    got = text("<table>\n<tr><th>版本</th>\n<th>发布\n日期</th></tr>\n"
               "<tr><td><p>3.15</p></td>\n<td><div>10 月 9 日</div></td></tr></table>")
    assert got.splitlines() == ["版本 | 发布 日期", "3.15 | 10 月 9 日"]
    assert text("<table><tr><td>甲<td>1<tr><td>乙<td></table>").splitlines()[0] == "甲 | 1"  # 没写结尾标签的


def test_line_breaks_in_the_source_are_spaces():
    got = text("<ol><li>\n <span>3.15.3</span>\n <span>Dec. 8</span>\n</li><li>3.15.2</li></ol>")
    assert got.splitlines() == ["3.15.3 Dec. 8", "3.15.2"]
    assert text("<pre>第一行\n第二行</pre>").splitlines() == ["第一行", "第二行"]


def test_a_layout_table_is_not_squeezed_into_one_line():
    long = "一大段正文。" * 60
    got = text(f"<table><tr><td>菜单</td><td><p>{long}</p>"
               "<table><tr><td>甲</td><td>1</td></tr></table><p>后一段</p></td></tr></table>")
    assert got.splitlines() == ["菜单", long, "甲 | 1", "后一段"]


def test_a_passage_cut_from_a_table_keeps_the_header():
    rows = "\n".join(f"第{i}款 | {i}00 元" for i in range(1, 60))
    got, _ = passages.pick(f"说明\n型号 | 价格\n{rows}", "第40款", 200)
    assert "型号 | 价格" in got and "第40款 | 4000 元" in got
    parts = passages.chunks(f"型号 | 价格\n{rows}\n表格后面的话。\n" + "别的话。\n" * 80, 200)
    assert "型号" not in parts[-1]
