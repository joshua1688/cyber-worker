"""邮件、幻灯片、电子书、通讯录：读到的是解开的字，不是编码。"""
from __future__ import annotations

import zipfile
from email.message import EmailMessage

import pytest

from cyber_worker.automation import documents
from cyber_worker.automation.agent.tools import local_files


def _mail(body: str, html: str = "") -> EmailMessage:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "周姐 <a@example.com>", "all@example.com", "年会改期"
    m["Date"] = "Mon, 28 Dec 2026 11:20:00 +0800"
    m.set_content(body, cte="base64")
    if html:
        m.add_alternative(html, subtype="html")
    return m


def test_a_mail_reads_as_words_with_its_attachments_named(tmp_path):
    m = _mail("改到 1 月 23 日\n湖滨楼")
    m.add_attachment(b"x", maintype="application", subtype="pdf", filename="菜单.pdf")
    f = tmp_path / "a.eml"
    f.write_bytes(m.as_bytes())
    assert "年会" not in f.read_text()
    text = local_files.page_of(f)
    for want in ("周姐", "主题：年会改期", "时间：2026-12-28 11:20（周一）", "附件：菜单.pdf", "改到 1 月 23 日", "湖滨楼"):
        assert want in text


def test_a_mail_with_only_a_web_page_keeps_its_table_rows(tmp_path):
    m = EmailMessage()
    m["Subject"] = "账单"
    m.set_content("<style>p{}</style><p>本月&nbsp;账单</p><table><tr><td>话费</td><td>58</td></tr></table>", subtype="html")
    f = tmp_path / "b.eml"
    f.write_bytes(m.as_bytes())
    lines = documents.lines_of(f)
    assert "话费\t58" in lines and not any("{" in x or "<" in x for x in lines)


def _pack(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)


def test_slides_come_in_showing_order_with_notes(tmp_path):
    f = tmp_path / "a.pptx"
    say = "<a:p><a:r><a:t>{}</a:t></a:r></a:p>".format
    _pack(f, {
        "ppt/presentation.xml": '<p:sldId id="1" r:id="r2"/><p:sldId id="2" r:id="r1"/>',
        "ppt/_rels/presentation.xml.rels": '<Relationship Id="r1" Target="slides/slide1.xml"/>'
                                           '<Relationship Id="r2" Target="slides/slide2.xml"/>',
        "ppt/slides/slide1.xml": "<a:p/>" + say("谢谢 &amp; 再见"), "ppt/slides/slide2.xml": say("开场"),
        "ppt/slides/_rels/slide2.xml.rels": '<Relationship Id="r1" Target="../notesSlides/notesSlide1.xml"/>',
        "ppt/notesSlides/notesSlide1.xml": say("先问好") + say("1")})
    assert documents.lines_of(f) == ["【第 1 页】", "开场", "备注：先问好", "【第 2 页】", "谢谢 & 再见"]


def test_a_book_reads_in_chapter_order(tmp_path):
    f = tmp_path / "a.epub"
    _pack(f, {
        "META-INF/container.xml": '<rootfile full-path="OEBPS/c.opf"/>',
        "OEBPS/c.opf": '<item id="b" href="2.xhtml"/><item id="a" href="1.xhtml"/><itemref idref="a"/><itemref idref="b"/>',
        "OEBPS/1.xhtml": "<head><title>x</title></head><p>第一章</p>", "OEBPS/2.xhtml": "<p>第二章</p>"})
    assert documents.lines_of(f) == ["第一章", "第二章"]


def test_contacts_are_one_line_each_with_the_total_first(tmp_path):
    f = tmp_path / "a.vcf"
    f.write_text("BEGIN:VCARD\nFN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=E5=BC=A0=E4=\n=B8=89\n"
                 "TEL;CELL:13800001234\nEND:VCARD\n"
                 "BEGIN:VCARD\nN:李;四;;;\nitem1.ORG:甲公司;市场部\nNOTE:老同学\\,\n 杭州\n"
                 "PHOTO;ENCODING=b:QUJD\n RUZH\nEND:VCARD\n")
    assert documents.lines_of(f) == [
        "共 2 个联系人", "1. 张三，13800001234", "2. 李 四，没有号码，单位 甲公司 市场部，备注 老同学,杭州"]


@pytest.mark.parametrize("name", ["a.pptx", "a.epub"])
def test_a_broken_file_says_so(tmp_path, name):
    f = tmp_path / name
    f.write_bytes(b"not a zip")
    assert "打不开" in local_files.page_of(f)
