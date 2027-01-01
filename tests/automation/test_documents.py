"""Word、Excel、PDF 的读写，搬文件、改名：不盖掉已有的，能搬回去。"""
from __future__ import annotations

from types import SimpleNamespace

import openpyxl
import pytest

from cyber_worker.automation import documents, file_convert, file_moves
from cyber_worker.automation.agent.tools import local_files
from cyber_worker.automation.live import LiveRunner
from cyber_worker.engine.planner.tools import read


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(local_files.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "下载").mkdir()
    return tmp_path


def _runner():
    r = LiveRunner(None)
    r._begin = lambda *a, **k: None
    r._files_row = lambda *a, **k: None
    return r


def _d(**args):
    return SimpleNamespace(args=args, think="")


def test_what_can_be_saved_is_told_the_same_in_both_places():
    assert read.SAVE_KINDS == documents.WRITABLE and read.CONVERT_KINDS == file_convert.TARGETS


def test_a_sheet_keeps_numbers_as_numbers_and_ids_as_text(tmp_path):
    f = tmp_path / "a.xlsx"
    documents.write(f, rows=[["商品", "数量", "电话", "备注"],
                              ["拿铁", "155", "13800001234", "=HYPERLINK(\"x\")"], ["合计", "=SUM(B2:B2)", "", "007"]])
    sheet = openpyxl.load_workbook(f).worksheets[0]
    assert sheet["B2"].value == 155 and sheet["C2"].value == "13800001234" and sheet["D3"].value == "007"
    assert sheet["D2"].data_type == "s" and sheet["B3"].data_type == "f"
    assert "拿铁\t155\t13800001234" in documents.lines_of(f)[2]


def test_a_word_file_has_real_headings_lists_and_tables(tmp_path):
    import docx
    f = tmp_path / "请假条.docx"
    documents.write(f, "# 请假条\n\n"
                       "王经理：\n\n- 事由：**办过户**\n1. 第一条\n\n"
                       "| 日期 | 天数 |\n| --- | --- |\n| 1 月 5 日 | 2 |\n\n赵敏")
    assert documents.lines_of(f) == ["请假条", "王经理：", "事由：办过户", "第一条", "日期\t天数", "1 月 5 日\t2", "赵敏"]
    names = [p.style.name for p in docx.Document(str(f)).paragraphs]
    assert names[0] == "Title" and "List Bullet" in names and "List Number" in names


def test_csv_opens_in_excel_without_garbling(tmp_path):
    documents.write(tmp_path / "a.csv", "| 名字 | 数 |\n|---|---|\n| 可颂 | 3 |")
    assert (tmp_path / "a.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    assert "可颂,3" in (tmp_path / "a.csv").read_text("utf-8-sig")


def test_a_broken_file_says_so_instead_of_crashing(home):
    f = home / "下载" / "坏.docx"
    f.write_bytes(b"not a zip")
    assert "打不开" in _runner()._read_local(None, _d(path=str(f)))


def test_a_scanned_pdf_is_looked_at(home):
    from PIL import Image
    f = home / "下载" / "扫描.pdf"
    page = Image.new("RGB", (200, 200), "white")
    page.save(f, save_all=True, append_images=[page] * documents.SCAN_PAGES)
    r = _runner()
    r.see = lambda shot, ask: "租金 3000 元"
    first = r._read_local(None, _d(path=str(f)))
    assert "租金 3000 元" in first and f"from: {documents.SCAN_PAGES + 1}" in first
    assert "看完了" in r._read_local(None, _d(path=str(f), **{"from": documents.SCAN_PAGES + 1}))


def test_saving_never_replaces_a_file_that_is_there(home):
    r = _runner()
    for _ in range(2):
        said = r._save_local(None, _d(name="笔记.txt", folder=str(home / "下载"), text="一二三"))
    assert "笔记 (2).txt" in said and (home / "下载" / "笔记.txt").read_text() == "一二三\n"
    assert "失败" in r._save_local(None, _d(name="a.txt", folder=str(home / ".ssh"), text="x"))
    assert "失败" in r._save_local(None, _d(name="a.txt", folder="/etc", text="x"))


def test_a_newer_version_replaces_only_what_this_task_saved_itself(home):
    r, run, folder = _runner(), SimpleNamespace(saved_files={}, tables=[], files=None), home / "下载"

    def save(text):
        return r._save_local(run, _d(name="报销.txt", folder=str(folder), text=text))

    save("第一版")
    assert "换掉了" in save("补全了") and (folder / "报销.txt").read_text() == "补全了\n"
    (folder / "报销.txt").write_text("用户自己改过的")
    assert "报销 (2).txt" in save("第三版") and (folder / "报销.txt").read_text() == "用户自己改过的"


def test_listing_marks_files_with_the_same_content(home):
    for n in ("纪要.docx", "纪要(1).docx"):
        (home / "下载" / n).write_bytes(b"same")
    (home / "下载" / "别的.txt").write_bytes(b"diff")
    assert local_files.listing(home / "下载").count("内容一模一样") == 1


def _folder(home, *names):
    for n in names:
        (home / "下载" / n).write_text(n)
    return home / "下载"


def test_moving_makes_folders_and_goes_back(home):
    d = _folder(home, "a.jpg", "b.pdf")
    done, failed, made = file_moves.move_all(d, [("a.jpg", "图片/a.jpg"), ("b.pdf", "文档/")], local_files.untouchable)
    assert len(done) == 2 and not failed and (d / "图片" / "a.jpg").exists() and (d / "文档" / "b.pdf").exists()
    assert file_moves.put_back(done, made) == 2 and sorted(p.name for p in d.iterdir()) == ["a.jpg", "b.pdf"]


def test_names_can_be_swapped_along_but_nothing_is_overwritten(home):
    d = _folder(home, "1.jpg", "2.jpg", "3.jpg")
    done, failed, _ = file_moves.move_all(d, [("1.jpg", "2.jpg"), ("2.jpg", "4.jpg"), ("没有.jpg", "x.jpg"), ("4.jpg", "3.jpg")],
                                          local_files.untouchable)
    assert (d / "2.jpg").read_text() == "1.jpg" and (d / "4.jpg").read_text() == "2.jpg" and (d / "3.jpg").read_text() == "3.jpg"
    assert len(done) == 2 and len(failed) == 2


def test_risky_moves_are_refused(home):
    d = _folder(home, "a.jpg", "b.db")
    risky = [("a.jpg", "a.exe"), ("b.db", "图/b.db"), ("a.jpg", "/etc/a.jpg"), ("a.jpg", "../.x/a.jpg")]
    done, failed, _ = file_moves.move_all(d, risky, local_files.untouchable)
    assert not done and len(failed) == 4


def _shot(path, size=(300, 400), color="red", mode="RGB"):
    from PIL import Image
    Image.new(mode, size, color).save(path)
    return path


def _pages(path):
    import pypdfium2
    with pypdfium2.PdfDocument(str(path)) as book:
        return [round(book[i].get_width()) for i in range(len(book))]


def test_pictures_and_pdfs_join_in_order_and_pages_are_picked(tmp_path):
    a, b, c = (_shot(tmp_path / f"{n}.png", (100 * n, 100)) for n in (1, 2, 3))
    one, = file_convert.convert([a, b, c], tmp_path / "合.pdf")
    first = _pages(one)
    assert first == sorted(first) and len(first) == 3
    two, = file_convert.convert([one], tmp_path / "合.pdf", pages="2-3")  # 同名的不盖掉
    assert two.name == "合 (2).pdf" and _pages(two) == first[1:]
    assert _pages(file_convert.convert([two, a], tmp_path / "再合.pdf")[0]) == [*first[1:], first[0]]
    assert [p.name for p in file_convert.convert([one], tmp_path / "页.jpg")] == ["页-1.jpg", "页-2.jpg", "页-3.jpg"]
    with pytest.raises(ValueError, match="一共 3 页"):
        file_convert.convert([one], tmp_path / "x.pdf", pages="3-5")


def test_a_photo_is_squeezed_under_the_limit_at_the_asked_width(tmp_path):
    import numpy as np
    from PIL import Image
    noise = np.random.default_rng(0).integers(0, 255, (400, 300, 3), dtype=np.uint8)
    Image.fromarray(noise).resize((1500, 2000)).save(tmp_path / "照.png")
    out, = file_convert.convert([tmp_path / "照.png"], tmp_path / "照.jpg", width=600, max_kb=120)
    assert Image.open(out).size == (600, 800) and out.stat().st_size <= 120 * 1024
    out, = file_convert.convert([tmp_path / "照.png"], tmp_path / "小.jpg", max_kb=40)  # 没定宽高：可以缩
    assert out.stat().st_size <= 40 * 1024


def test_transparent_parts_become_white_not_black(tmp_path):
    from PIL import Image
    _shot(tmp_path / "图.png", (20, 20), (0, 0, 0, 0), "RGBA")
    out, = file_convert.convert([tmp_path / "图.png"], tmp_path / "图.jpg")
    assert Image.open(out).getpixel((5, 5)) == (255, 255, 255)


def test_an_iphone_photo_opens(tmp_path):
    import pillow_heif
    from PIL import Image
    pillow_heif.from_pillow(Image.new("RGB", (64, 48), "blue")).save(tmp_path / "IMG.HEIC")
    out, = file_convert.convert([tmp_path / "IMG.HEIC"], tmp_path / "IMG.jpg")
    assert Image.open(out).size == (64, 48)


def test_the_tool_reports_sizes_and_what_could_not_be_squeezed(home):
    f = _shot(home / "下载" / "a.png")
    said = _runner()._convert_local(None, _d(files=[str(f)], name="a.jpg", max_kb=0.1, width=300))
    assert "300×400" in said and "压不到" in said and f.exists()
    (home / "下载" / "坏.pdf").write_bytes(b"no")
    assert "打不开" in _runner()._convert_local(None, _d(files=[str(home / "下载" / "坏.pdf")], name="b.pdf"))


def test_looking_at_an_iphone_photo_hands_over_a_jpeg(home):
    import pillow_heif
    from PIL import Image
    pillow_heif.from_pillow(Image.new("RGB", (64, 48), "blue")).save(home / "下载" / "a.heic")
    got = []
    r = _runner()
    r.see = lambda shot, ask: got.append(shot[:3]) or "一片蓝"
    assert "一片蓝" in r._read_local(None, _d(path=str(home / "下载" / "a.heic"))) and got == [b"\xff\xd8\xff"]


def test_a_letter_is_signed_on_the_right_and_no_tags_are_printed(tmp_path):
    import docx
    f = tmp_path / "信.docx"
    documents.write(f, "<h1 align=\"center\">申请</h1>\n王老师：<br>您好\n---\n"
                       "<div style=\"text-align: right\">\n**林晓**\n1月5日\n</div>\n"
                       "字数 <500 个\n______\n| 项 | 值 |\n|---|---|\n| **甲** | 1 |\n")
    book = docx.Document(str(f))
    assert [(p.text, p.alignment and p.alignment.name) for p in book.paragraphs] == [
        ("申请", "CENTER"), ("王老师：", None), ("您好", None), ("林晓", "RIGHT"),
        ("1月5日", "RIGHT"), ("字数 <500 个", None), ("______", None)]
    assert book.tables[0].cell(1, 0).text == "甲" and book.tables[0].cell(1, 0).paragraphs[0].runs[0].bold


def test_changing_ones_own_copy_again_keeps_one_file_and_shows_the_new_lines(tmp_path, monkeypatch):
    home = tmp_path / "home"
    folder = home / "文档"
    folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    source = folder / "方案.txt"
    source.write_text("负责人：小周\n布置\t小周\n", "utf-8")
    r, run = _runner(), SimpleNamespace(saved_files={}, tables=[], files=None)

    def change(path, old, new):
        return r._save_replaced(run, _d(**{"from": str(path), "name": "方案v2.txt", "replace": [{"old": old, "new": new}]}))

    first = change(source, "小周", "小吴")
    assert "原来的没动" in first and "布置\t小吴" in first and "不用再读一遍" in first
    assert "换掉了" in change(folder / "方案v2.txt", "布置\t小吴", "布置\t小周")
    assert (folder / "方案v2.txt").read_text("utf-8") == "负责人：小吴\n布置\t小周\n"
    assert sorted(x.name for x in folder.iterdir()) == ["方案.txt", "方案v2.txt"]
    assert "只写一格里的字" in change(source, "没有\t的", "x")


def test_shifting_subtitles_saves_a_new_file_through_the_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    folder = tmp_path / "home" / "文档"
    folder.mkdir(parents=True)
    source = folder / "片.srt"
    source.write_text("1\n00:00:01,000 --> 00:00:02,000\n甲\n", "utf-8")
    run = SimpleNamespace(saved_files={}, tables=[], files=None)
    said = _runner()._save_replaced(run, _d(**{"from": str(source), "name": "片_新.srt", "shift": [{"by": 2.5}]}))
    assert "挪了 1 条" in said and "原来的没动" in said
    assert "00:00:03,500 --> 00:00:04,500" in (folder / "片_新.srt").read_text("utf-8")


def test_a_calendar_file_gets_the_fields_every_calendar_needs(tmp_path):
    f = tmp_path / "日程.ics"
    event = "BEGIN:VEVENT\nDTSTART:20270103T190000\nSUMMARY:聚会\nEND:VEVENT"
    named = event.replace("SUMMARY", "UID:a1\nSUMMARY")
    documents.write(f, f"BEGIN:VCALENDAR\nVERSION:2.0\n{event}\n{named}\nEND:VCALENDAR")
    said = f.read_bytes().decode("utf-8")
    assert said.count("UID:") == 2 and said.count("DTSTAMP:") == 2 and "UID:a1\r\n" in said
    assert "DTSTART:20270103T190000\r\nSUMMARY:聚会" in said and "\n" not in said.replace("\r\n", "")
    documents.write(tmp_path / "b.ics", event)
    assert (tmp_path / "b.ics").read_text("utf-8").startswith("BEGIN:VCALENDAR")


def test_a_small_script_is_saved_as_written_once_it_parses(tmp_path):
    import pytest

    from cyber_worker.engine.planner.checks import check
    from cyber_worker.engine.planner.situation import Rejected, Situation

    def save(text):
        raw = {"think": "", "tool": "save_file", "goal": "写脚本", "task_title": "写脚本", "strategy": "写",
               "args": {"name": "sort.py", "text": text}}
        return check(raw, Situation(task="写个小脚本"))
    code = 'if __name__ == "__main__":\n    print("<b>", {"a": 1})'
    assert save(code).args["text"] == code
    with pytest.raises(Rejected, match="第 2 行"):
        save("def f():\nprint(1)")
    documents.write(tmp_path / "sort.py", code)
    assert (tmp_path / "sort.py").read_text("utf-8") == code + "\n"
