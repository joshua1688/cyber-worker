"""自己解不开的办公文件（老版 Word / Excel / PPT、Numbers、Pages、RTF）：借系统的预览（Quick Look）
转成网页或 PDF 再取字。

只有 Mac 有；别的系统、转不出来的，说清楚怎么办。
"""
from __future__ import annotations

import html
import re
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

from cyber_worker.automation.encoded_docs import html_lines

KINDS = (".doc", ".xls", ".ppt", ".rtf", ".numbers", ".pages")
PREVIEW_SEC = 25.0
RESAVE = "请用户在原来的软件里另存成 docx / xlsx / pptx / pdf 再发来"
_TAB = re.compile(r'class="TabHeader">([^<]*)</div>\s*<a href="(Attachment\d+\.html)"')  # 有好几张表时，第一页只是标签


def _pages(made: Path) -> Iterator[str]:
    """网页写法的预览：一张张表按标签的顺序，前面写表名。"""
    first = made / "Preview.html"
    if not first.exists():
        return
    page = first.read_text(encoding="utf-8", errors="replace")
    tabs = _TAB.findall(page)
    if not tabs:
        yield from html_lines(page)
    for name, file in tabs:
        yield f"【工作表：{html.unescape(name)}】"
        yield from html_lines((made / file).read_text(encoding="utf-8", errors="replace"))


def _packed_pdf(path: Path, out: Path) -> Path | None:
    """Numbers、Pages 有时把整份的 PDF 存在自己里面。"""
    if not zipfile.is_zipfile(path):
        return None
    with zipfile.ZipFile(path) as pack:
        name = next((n for n in pack.namelist() if n.lower() == "quicklook/preview.pdf"), "")
        if name:
            (out / "Preview.pdf").write_bytes(pack.read(name))
            return out / "Preview.pdf"
    return None


def lines_of(path: Path, pdf: Callable[[Path], Iterator[str]]) -> list[str]:
    if sys.platform != "darwin":
        raise ValueError(f"「{path.name}」这种格式这台电脑上读不了：{RESAVE}")
    if path.suffix.lower() == ".rtf":
        got = subprocess.run(["textutil", "-convert", "html", "-stdout", str(path)], capture_output=True, timeout=PREVIEW_SEC)
        return list(html_lines(got.stdout.decode("utf-8", "replace")))
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        try:
            subprocess.run(["qlmanage", "-o", tmp, "-p", str(path)], capture_output=True, timeout=PREVIEW_SEC)
        except (OSError, subprocess.TimeoutExpired):
            pass
        made = next(out.glob("*.qlpreview"), out)
        lines = list(_pages(made))
        paper = next((p for p in made.iterdir() if p.suffix.lower() == ".pdf"), None) or _packed_pdf(path, out)
        if not lines and paper is not None:
            lines = list(pdf(paper))
    if not lines:
        raise ValueError(f"「{path.name}」这种格式没读出字来：{RESAVE}")
    return lines
