"""字不是现成写在文件里的几种格式，解开成一行行文字：邮件、幻灯片、电子书、手机导出的通讯录。

原样交给模型的话，它只能去猜编码后面是什么字，猜错了自己也不知道。
"""
from __future__ import annotations

import html
import posixpath
import quopri
import re
import zipfile
from collections.abc import Iterator
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import cast
from urllib.parse import unquote

MAIL, SLIDES, BOOK, CONTACTS = ".eml", ".pptx", ".epub", ".vcf"
KINDS = (MAIL, SLIDES, BOOK, CONTACTS)
PART_MAX = 20 * 1024 * 1024  # 压缩包里一个文件解开最多这么大
_HEADS = (("From", "发件人"), ("To", "收件人"), ("Cc", "抄送"), ("Date", "时间"), ("Subject", "主题"))
_HIDDEN = re.compile(r"(?is)<(script|style|head)\b.*?</\1\s*>|<!--.*?-->")
_BREAK = re.compile(r"(?i)<(?:br|/p|/div|/tr|/li|/h[1-6]|/table|/blockquote)\b[^>]*>")
_CELL = re.compile(r"(?i)</t[dh]\s*>")
_TAG = re.compile(r"<[^>]+>")


def lines_of(path: Path) -> Iterator[str]:
    return {MAIL: _mail, SLIDES: _slides, BOOK: _book, CONTACTS: _contacts}[path.suffix.lower()](path)


def html_lines(page: str) -> Iterator[str]:
    """网页写法的正文 → 一行行的字；表格一行的几格用制表符隔开。"""
    text = " ".join(_HIDDEN.sub("", page).split())
    text = html.unescape(_TAG.sub("", _CELL.sub("\t", _BREAK.sub("\n", text))))
    yield from (line for raw in text.split("\n") if (line := raw.strip()))


def _mail(path: Path) -> Iterator[str]:
    mail = cast(EmailMessage, message_from_bytes(path.read_bytes(), policy=policy.default))
    yield from (f"{name}：{_when(str(mail[key])) if key == 'Date' else mail[key]}" for key, name in _HEADS if mail[key])
    if files := [n for part in mail.iter_attachments() if (n := part.get_filename())]:
        yield "附件：" + "、".join(files)
    body = mail.get_body(("plain", "html"))
    if body is None:
        return
    text = str(body.get_content())
    yield ""
    yield from html_lines(text) if body.get_content_type() == "text/html" else (x.rstrip() for x in text.splitlines())


def _when(text: str) -> str:
    """「Mon, 28 Dec 2026 11:20:00 +0800」→「2026-12-28 11:20（周一）」。"""
    try:
        at = parsedate_to_datetime(text)
    except ValueError:
        return text
    return f"{at:%Y-%m-%d %H:%M}（周{'一二三四五六日'[at.weekday()]}）"


def _part(pack: zipfile.ZipFile, name: str) -> str:
    if pack.getinfo(name).file_size > PART_MAX:
        raise ValueError("里面的内容太大")
    return pack.read(name).decode("utf-8", "replace")


def _slides(path: Path) -> Iterator[str]:
    """照放映的先后，一页一页；备注跟在那一页后面。"""
    with zipfile.ZipFile(path) as pack:
        order = _linked(pack, "ppt/presentation.xml", r'<p:sldId\b[^>]*\br:id="([^"]+)"')
        for n, slide in enumerate(order, 1):
            yield f"【第 {n} 页】"
            yield from _paragraphs(_part(pack, slide))
            for note in (x for x in _targets(pack, slide).values() if "/notesSlide" in x):
                if said := [x for x in _paragraphs(_part(pack, note)) if not x.isdigit()]:  # 只有数字的是页码
                    yield "备注：" + " ".join(said)


def _paragraphs(xml: str) -> Iterator[str]:
    for block in re.findall(r"(?s)<a:p\b[^>]*>(.*?)</a:p>", re.sub(r"<a:p\s*/>", "", xml)):
        if text := html.unescape("".join(re.findall(r"(?s)<a:t\b[^>]*>(.*?)</a:t>", block))).strip():
            yield text


def _targets(pack: zipfile.ZipFile, name: str) -> dict[str, str]:
    """这一份连着的别的几份：编号 → 压缩包里的路径。"""
    folder, base = posixpath.split(name)
    rels = f"{folder}/_rels/{base}.rels"
    if rels not in pack.namelist():
        return {}
    out = {}
    for tag in re.findall(r"<Relationship\b[^>]*>", _part(pack, rels)):
        got = dict(re.findall(r'(\w+)="([^"]*)"', tag))
        if got.get("TargetMode") != "External" and "Id" in got and "Target" in got:
            out[got["Id"]] = posixpath.normpath(posixpath.join(folder, got["Target"])).lstrip("/")
    return out


def _linked(pack: zipfile.ZipFile, name: str, pattern: str) -> list[str]:
    links = _targets(pack, name)
    return [links[i] for i in re.findall(pattern, _part(pack, name)) if i in links]


def _book(path: Path) -> Iterator[str]:
    with zipfile.ZipFile(path) as pack:
        found = re.search(r'full-path="([^"]+)"', _part(pack, "META-INF/container.xml"))
        if found is None:
            raise ValueError("里面没有目录")
        index = _part(pack, found[1])
        items = [dict(re.findall(r'([\w-]+)="([^"]*)"', tag)) for tag in re.findall(r"<(?:\w+:)?item\b[^>]*>", index)]
        where = {x["id"]: x["href"] for x in items if "id" in x and "href" in x}
        folder = posixpath.dirname(found[1])
        for ref in re.findall(r'<(?:\w+:)?itemref\b[^>]*\bidref="([^"]+)"', index):
            name = posixpath.normpath(posixpath.join(folder, unquote(html.unescape(where.get(ref, "")))))
            if name in pack.namelist():
                yield from html_lines(_part(pack, name))


def _contacts(path: Path) -> Iterator[str]:
    """一个人一行，前面写总数：照原样一个人要占五六行，人一多就数错、漏看。"""
    people: list[dict[str, list[str]]] = []
    for name, value in _card_fields(path):
        if name == "BEGIN":
            people.append({})
        elif people and name in _CARD and value.strip(" ;"):
            shown = " ".join(x for x in re.split(r"(?<!\\);", value) if x.strip())
            people[-1].setdefault(name, []).append(re.sub(r"\\([,;\\])", r"\1", shown.replace("\\n", " ")).strip())
    yield f"共 {len(people)} 个联系人"
    for n, one in enumerate(people, 1):
        called = (one.pop("FN", None) or one.get("N") or ["（没有名字）"])[0]
        one.pop("N", None)
        rest = [f"{label}{'、'.join(dict.fromkeys(one[k]))}" for k, label in _CARD.items() if k in one]
        yield "，".join([f"{n}. {called}", *([] if "TEL" in one else ["没有号码"]), *rest])


_CARD = {"FN": "", "N": "", "TEL": "", "EMAIL": "邮箱 ", "ORG": "单位 ", "TITLE": "职务 ", "ADR": "地址 ", "BDAY": "生日 ",
         "NOTE": "备注 "}


def _card_fields(path: Path) -> Iterator[tuple[str, str]]:
    """每一项的名字和内容。老手机把中文写成「=E5=BC=A0」：解开；太长折到下一行的接回来。"""
    data = path.read_bytes()
    text = data.decode("utf-8-sig") if _is_utf8(data) else data.decode("gb18030", "replace")
    text = re.sub(r"=\r?\n", "", text) if "QUOTED-PRINTABLE" in text.upper() else text
    for line in re.sub(r"\r?\n[ \t]", "", text).splitlines():
        head, colon, value = line.partition(":")
        if colon and "QUOTED-PRINTABLE" in head.upper():
            charset = re.search(r"(?i)CHARSET=([\w-]+)", head)
            raw = quopri.decodestring(value.encode("utf-8"))
            try:
                value = raw.decode(charset[1] if charset else "utf-8", "replace")
            except LookupError:
                value = raw.decode("utf-8", "replace")
        yield head.split(";")[0].rsplit(".", 1)[-1].strip().upper(), value  # 苹果写成「item1.TEL」


def _is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True
