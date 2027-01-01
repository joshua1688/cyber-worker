"""Word、Excel、PDF 的读和写：读成一行行文字，写成打开就能用的文件。不管路径能不能碰（见 agent/tools/local_files）。"""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator, Sequence
from datetime import date, datetime, time
from pathlib import Path

from cyber_worker.automation import calendar_file, encoded_docs, previewed_docs

WORD, SHEET, PDF = (".docx",), (".xlsx", ".xlsm"), (".pdf",)
READABLE = (*WORD, *SHEET, *PDF, *encoded_docs.KINDS, *previewed_docs.KINDS)
# 纯文字的格式：照原样写
TEXTS = (".txt", ".md", ".srt", ".vtt", ".ass", ".lrc", ".ics", ".vcf", ".html", ".json", ".xml", ".yaml", ".tsv", ".log", ".ini")
CODE = (".py", ".js", ".css", ".sql", ".sh", ".bat")  # 单个文件的小脚本：只存下来，不运行
WRITABLE = (".docx", ".xlsx", ".csv", *TEXTS, *CODE)
SCAN_PAGES = 6    # 扫描的 PDF 一次最多看几页图
SCAN_SCALE = 2.0  # 按 144 dpi 画出来，小字看得清
_NUMBER = re.compile(r"-?(?:0|[1-9]\d{0,14})(?:\.\d+)?")
_FORMULA = re.compile(r"=(?:SUM|AVERAGE|COUNT|COUNTA|MAX|MIN|ROUND)\([A-Z0-9:,. ]+\)|=[A-Z]{1,2}\d+(?:[-+*/][A-Z]{0,2}\d+)+")
_ITEM = re.compile(r"\s*(?:([-*•])|\d+[.、)])\s+(.+)")
# 正文里夹的网页写法：靠右、居中照着排，别的标签去掉，不能原样印在纸上
_ALIGN = re.compile(r"""<(p|div|center|h[1-6])\b"""
                    r"""(?:[^<>]*?\b(?:align\s*=\s*["']?|text-align\s*:\s*)(left|right|center))?[^<>]*>""", re.I)
_TAGS = re.compile(r"</?(?:p|div|center|span|font|h[1-6]|b|strong|i|em|u|br)\b[^<>]*>", re.I)
_BOLD = re.compile(r"</?(?:b|strong)>", re.I)
_LINE = re.compile(r"\s*(?:-{3,}|\*{3,})\s*")
_RULE = re.compile(r"\|?[\s:|-]*-{2,}[\s:|-]*")


# ---------- 读 ----------
def lines_of(path: Path) -> list[str]:
    """文件里的字。打不开、加了密码的抛 ValueError（给用户看的原因）。"""
    kind = path.suffix.lower()
    if kind in previewed_docs.KINDS:
        return previewed_docs.lines_of(path, _pdf)
    read = _word if kind in WORD else _sheet if kind in SHEET else \
        encoded_docs.lines_of if kind in encoded_docs.KINDS else _pdf
    try:
        return list(read(path))
    except Exception as e:  # 三个库各有各的异常，坏文件什么都可能抛
        locked = "password" in str(e).lower() or path.open("rb").read(4) == b"\xd0\xcf\x11\xe0"
        raise ValueError(f"「{path.name}」" + ("加了密码，打不开" if locked else "打不开，文件可能坏了")) from e


def _word(path: Path) -> Iterator[str]:
    import docx
    from docx.table import Table
    for block in docx.Document(str(path)).iter_inner_content():
        if isinstance(block, Table):
            yield from ("\t".join(" ".join(c.text.split()) for c in row.cells) for row in block.rows)
        elif block.text.strip():
            yield from block.text.splitlines()


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d" if value.time() == time() else "%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return f"{value:.10g}"
    return " ".join(str(value).split())


def _sheet(path: Path) -> Iterator[str]:
    import openpyxl
    book = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            yield f"【工作表：{sheet.title}】"
            for row in sheet.iter_rows(values_only=True):
                cells = [_cell(v) for v in row]
                if any(cells):
                    yield "\t".join(cells).rstrip("\t")
    finally:
        book.close()


def _pdf(path: Path) -> Iterator[str]:
    import pypdfium2
    with pypdfium2.PdfDocument(str(path)) as book:
        pages = [page.get_textpage().get_text_bounded() for page in book]
    if not any(p.strip() for p in pages):
        return
    for n, text in enumerate(pages, 1):
        yield f"【第 {n} 页】" + ("" if text.strip() else "（这一页是图，没有字）")
        yield from (line.rstrip() for line in text.splitlines() if line.strip())


def pages_as_images(path: Path, start: int = 1) -> tuple[list[bytes], int]:
    """扫描的 PDF（没有字）：从第 start 页起的几页画成 PNG，和一共几页。"""
    import pypdfium2
    out = []
    with pypdfium2.PdfDocument(str(path)) as book:
        for i in range(max(0, start - 1), min(start - 1 + SCAN_PAGES, len(book))):
            data = io.BytesIO()
            book[i].render(scale=SCAN_SCALE).to_pil().save(data, "PNG")
            out.append(data.getvalue())
        return out, len(book)


# ---------- 写 ----------
def free_name(path: Path) -> Path:
    """已经有同名的就加 (2)、(3)：从不盖掉原来的文件。"""
    n, out = 1, path
    while out.exists():
        n += 1
        out = path.with_name(f"{path.stem} ({n}){path.suffix}")
    return out


def rows_in(text: str) -> list[list[str]]:
    """Markdown 表格 → 一行行的格子。"""
    return [[c.strip() for c in line.strip().strip("|").split("|")] for line in text.splitlines()
            if "|" in line and not _RULE.fullmatch(line.strip())]


def write(path: Path, text: str = "", rows: Sequence[Sequence[object]] = ()) -> None:
    kind = path.suffix.lower()
    table = [[("" if c is None else str(c)) for c in r] for r in rows]
    if kind in (".xlsx", ".csv"):
        table = table or rows_in(text) or [[line] for line in text.splitlines()]
    if kind == ".xlsx":
        _write_sheet(path, table)
    elif kind == ".csv":
        with path.open("x", encoding="utf-8-sig", newline="") as f:  # 带 BOM：Excel 打开中文不乱码
            csv.writer(f).writerows(table)
    elif kind == ".docx":
        _write_word(path, text, table)
    elif kind == ".ics" and "BEGIN:VEVENT" in text:
        with path.open("x", encoding="utf-8", newline="") as f:
            f.write(calendar_file.completed(text))
    else:
        with path.open("x", encoding="utf-8") as f:
            f.write(text + ("\n" if text else "") + "".join("| " + " | ".join(r) + " |\n" for r in table))


def _write_sheet(path: Path, table: list[list[str]]) -> None:
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    book = openpyxl.Workbook()
    sheet = book.worksheets[0]
    for y, row in enumerate(table, 1):
        for x, text in enumerate(row, 1):
            cell = sheet.cell(y, x)
            if _NUMBER.fullmatch(text) and len(text) < 11:  # 能求和的数按数存；手机号、编号这类长数字、0 开头的按字存
                cell.value = float(text) if "." in text else int(text)
            else:
                cell.value = text
                if text.startswith("=") and not _FORMULA.fullmatch(text):  # 别处抄来的字不当公式执行
                    cell.data_type = "s"
            if y == 1:
                cell.font = Font(bold=True)
    for x in range(1, max(map(len, table), default=0) + 1):
        wide = max(sum(2 if ord(ch) > 0x2E80 else 1 for ch in r[x - 1]) for r in table if len(r) >= x)
        sheet.column_dimensions[get_column_letter(x)].width = min(60, max(9, wide + 3))
    sheet.freeze_panes = "A2" if len(table) > 1 else None
    book.save(str(path))


def _aligned(text: str) -> Iterator[tuple[str, str]]:
    """一行行的字和它靠哪边（left / center / right，没说是空的）。一对标签里包着几行的都算。"""
    side = ""
    for line in re.sub(r"<br\s*/?>", "\n", text, flags=re.I).splitlines():
        if m := _ALIGN.search(line):
            side = "center" if m[1].lower() == "center" else (m[2] or "").lower()
        plain = _TAGS.sub("", _BOLD.sub("**", line))
        if plain.strip() or not _TAGS.search(line):  # 只有标签的一行不留空段
            yield plain, side
        if re.search(r"</(?:p|div|center|h[1-6])\s*>", line, re.I):
            side = ""


def _write_word(path: Path, text: str, table: list[list[str]]) -> None:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    book = docx.Document()
    normal = book.styles["Normal"]
    normal.font.name = "Arial"
    normal.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "宋体")  # 不设的话中文字体随机器变

    def bold_parts(p, line: str) -> None:
        for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", line)):
            if part:
                p.add_run(part).bold = bool(i % 2) or None

    def grid(cells: list[list[str]]) -> None:
        box = book.add_table(rows=0, cols=max(map(len, cells)), style="Table Grid")
        for r in cells:
            for cell, one in zip(box.add_row().cells, r, strict=False):
                bold_parts(cell.paragraphs[0], one)

    block: list[str] = []
    for line, side in [*_aligned(text), ("", "")]:
        if line.strip().startswith("|"):
            block.append(line)
            continue
        if block:
            grid(rows_in("\n".join(block)) or [[""]])
            block = []
        if head := re.match(r"(#{1,4})\s+(.+)", line):
            p = book.add_heading(head[2].replace("**", ""), level=len(head[1]) - 1 or 0)
        elif item := _ITEM.fullmatch(line):
            bold_parts(p := book.add_paragraph(style="List Bullet" if item[1] else "List Number"), item[2])
        elif line.strip() and not _LINE.fullmatch(line):
            bold_parts(p := book.add_paragraph(), line.strip() if side else line)
        else:
            continue
        if side:
            p.alignment = getattr(WD_ALIGN_PARAGRAPH, side.upper())
    if table:
        grid(table)
    book.save(str(path))
