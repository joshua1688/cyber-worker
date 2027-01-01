"""照一份文件换几处字另存：排版留着，跨截的字也换得到。"""
import docx
import openpyxl
import pytest

from cyber_worker.automation import doc_replace, documents
from cyber_worker.engine.planner.situation import Rejected
from cyber_worker.engine.planner.tools import read


def test_word_keeps_its_format(tmp_path):
    src, out = tmp_path / "合同.docx", tmp_path / "新.docx"
    d = docx.Document()
    p = d.add_paragraph("甲方：")
    p.add_run("青").bold = True
    p.add_run("禾公司，盖章")
    d.add_table(rows=1, cols=1).cell(0, 0).text = "青禾公司"
    d.save(str(src))
    assert doc_replace.replace(src, out, [("青禾公司", "木瓜公司"), ("没有的", "x")]) == [2, 0]
    new = docx.Document(str(out))
    assert new.paragraphs[0].text == "甲方：木瓜公司，盖章" and new.paragraphs[0].runs[1].bold
    assert new.tables[0].cell(0, 0).text == "木瓜公司"
    assert "青禾公司" in documents.lines_of(src)[0]  # 原来的没动


def test_excel_words_and_numbers_change_but_formulas_stay(tmp_path):
    src, out = tmp_path / "价目.xlsx", tmp_path / "新.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["拿铁", 28])
    book.active.append(["合计", "=B1*2"])
    book.save(str(src))
    assert doc_replace.replace(src, out, [("拿铁", "美式"), ("28", "25")]) == [1, 1]
    rows = [[c.value for c in r] for r in openpyxl.load_workbook(str(out)).active.iter_rows()]
    assert rows == [["美式", 25], ["合计", "=B1*2"]]


def test_the_same_word_left_elsewhere_is_listed():
    lines = ["负责人：小吴。", "布置\t小周，12 月 29 日前", "单价 80"]
    assert doc_replace.leftovers(lines, [("负责人：小周", "负责人：小吴")]) == [("小周", [lines[1]])]
    assert not doc_replace.leftovers(lines, [("定价：80", "定价：90"), ("小周", "小吴"), ("地点：布", "地点：布置")])


def test_plain_text_keeps_its_encoding(tmp_path):
    src, out = tmp_path / "旧.txt", tmp_path / "新.txt"
    src.write_bytes("张三，张三\r\n".encode("gb18030"))
    assert doc_replace.replace(src, out, [("张三", "李四")]) == [2]
    assert out.read_bytes() == "李四，李四\r\n".encode("gb18030")
    assert doc_replace.replace(src, tmp_path / "没有.txt", [("王五", "x")]) == [0] and not (tmp_path / "没有.txt").exists()


def test_what_to_write_when_changing_a_file():
    form = read._save_form
    assert form("save_file", {"from": "/a/合同.docx", "replace": [{"old": "a", "new": ""}]}, None)["name"] == "合同.docx"
    with pytest.raises(Rejected, match="replace"):
        form("save_file", {"from": "/a/合同.docx"}, None)
    with pytest.raises(Rejected, match="后缀"):
        form("save_file", {"from": "/a/合同.docx", "name": "新.pdf", "replace": [{"old": "a", "new": "b"}]}, None)
    assert documents.WRITABLE == read.SAVE_KINDS
