"""list_files / read_file：看本机文件夹里有什么、读一个文件的内容（只读）。

只碰主文件夹里看得见的东西：隐藏文件夹、配置 / 数据库 / 密钥这类不读（规矩和发文件 attach 同一套）。
文本按行号分页交回，图片交给模型照问的看，其他二进制只说是什么、多大。
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from cyber_worker.engine import planner
from cyber_worker.engine.units import file_size
from cyber_worker.flow.agent.registry import Turn, tool
from cyber_worker.flow.agent.tools.attach import SECRET_SUFFIXES

ENTRIES_MAX = 200  # list_files 一次最多列几项
WALK_MAX = 20000  # 带 pattern 往下找时最多看多少项（防止在很大的文件夹里走太久）
PAGE_LINES = 400  # read_file 一次最多给几行
LINE_MAX = 2000  # 一行太长只给前面这些字
CHARS_MAX = 24000  # read_file 一次最多给多少字
JSON_MAX = 2 * 1024 * 1024  # 这么大以内的 JSON 排成多行再读（一整行的 JSON 分不了页）
SNIFF = 8192  # 看开头这么多字节判断是不是文本
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")


def checked(path: str, home: Path | None = None) -> tuple[Path | None, str]:
    """能不能读：能回 (绝对路径, "")，不能回 (None, 一句原因)。相对路径按工作室的目录算。"""
    home = (home or Path.home()).resolve()
    raw = str(path or "").strip()
    if not raw:
        return None, "没写路径"
    try:
        p = Path(raw).expanduser().resolve()
        inside = p.relative_to(home)
    except (OSError, ValueError):
        return None, f"「{raw}」不在你的主文件夹里，不读"
    if any(part.startswith(".") for part in inside.parts):
        return None, f"「{p.name}」在隐藏文件夹里或是隐藏文件，不读"
    if p.suffix.lower() in SECRET_SUFFIXES:
        return None, f"「{p.name}」是配置 / 数据库 / 密钥这类文件，不读"
    if not p.exists():
        return None, f"「{raw}」不存在（路径不对？先用 list_files 看上一层文件夹里有什么）"
    return p, ""


def _when(p: Path) -> str:
    try:
        return datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return ""


def _entry(p: Path, base: Path) -> str:
    rel = p.relative_to(base).as_posix()
    if p.is_dir():
        return f"- {rel}/"
    try:
        size = file_size(p.stat().st_size)
    except OSError:
        size = "?"
    return f"- {rel}（{size}，{_when(p)}）"


def listing(folder: Path, pattern: str = "") -> str:
    """一个文件夹里有什么：文件夹在前、再按名字；带 pattern（glob，如 *.json、**/*.srt）就往下找符合的。"""
    found: list[Path] = []
    if pattern:
        seen = 0
        for p in folder.glob(pattern):
            seen += 1
            if seen > WALK_MAX:
                break
            if any(part.startswith(".") for part in p.relative_to(folder).parts):
                continue
            found.append(p)
    else:
        found = [p for p in folder.iterdir() if not p.name.startswith(".")]
    found.sort(key=lambda p: (not p.is_dir(), p.relative_to(folder).as_posix().casefold()))
    if not found:
        return f"「{folder}」里" + (f"没有符合「{pattern}」的" if pattern else "是空的")
    head = f"「{folder}」里" + (f"符合「{pattern}」的" if pattern else "") + f"有 {len(found)} 项"
    lines = [_entry(p, folder) for p in found[:ENTRIES_MAX]]
    more = f"\n（只列了前 {ENTRIES_MAX} 项：用 pattern 缩小范围）" if len(found) > ENTRIES_MAX else ""
    return head + "：\n" + planner.as_data("\n".join(lines)) + more


def _encoding(head: bytes) -> str | None:
    """开头几 KB 看编码：不是文本回 None。"""
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if b"\x00" in head:
        return None
    for enc in ("utf-8", "gb18030"):
        try:
            head.decode(enc)
            return enc
        except UnicodeDecodeError as e:
            if e.start >= len(head) - 4:  # 只是截在一个字中间
                return enc
    return None


def _lines(p: Path, enc: str) -> list[str]:
    if p.suffix.lower() == ".json" and p.stat().st_size <= JSON_MAX:
        try:
            text = p.read_text(encoding=enc)
            data = json.loads(text)
            return json.dumps(data, ensure_ascii=False, indent=2).splitlines()
        except (OSError, ValueError):
            pass
    with p.open(encoding=enc, errors="replace") as f:
        return f.read().splitlines()


def page_of(p: Path, start: int = 1, count: int = PAGE_LINES) -> str:
    """一个文本文件从第 start 行起的一页，带行号；不是文本回一句说明。"""
    try:
        with p.open("rb") as f:
            head = f.read(SNIFF)
    except OSError as e:
        return f"读不了「{p.name}」：{e.strerror or e}"
    enc = _encoding(head)
    if enc is None:
        return f"「{p.name}」不是文本文件（{p.suffix or '没有扩展名'}，{file_size(p.stat().st_size)}），read_file 读不了它的内容"
    lines = _lines(p, enc)
    total = len(lines)
    if total == 0:
        return f"「{p}」是空文件"
    start = max(1, start)
    if start > total:
        return f"「{p.name}」只有 {total} 行，没有第 {start} 行"
    count = max(1, min(count or PAGE_LINES, PAGE_LINES))
    out: list[str] = []
    used = 0
    end = start - 1
    for i in range(start - 1, min(total, start - 1 + count)):
        line = lines[i]
        if len(line) > LINE_MAX:
            line = line[:LINE_MAX] + f"……（这行还有 {len(line) - LINE_MAX} 字）"
        row = f"{i + 1}\t{line}"
        if out and used + len(row) > CHARS_MAX:
            break
        out.append(row)
        used += len(row) + 1
        end = i + 1
    more = f"\n（还有 {total - end} 行：接着读写 from: {end + 1}）" if end < total else ""
    return f"读了「{p}」第 {start}–{end} 行（共 {total} 行）：\n" + planner.as_data("\n".join(out)) + more


class LocalFileTools:
    """LiveRunner 的一部分：see 由工作室接上（模型看一张图，回答一段话），读图片文件时用。"""
    see: Callable[[bytes, str], str] | None = None
    _begin: Callable[..., Any]

    def _list_folder(self, run, d) -> str:
        folder, why = checked(str(d.args.get("path") or ""))
        if folder is None:
            return f"list_files 失败：{why}"
        if not folder.is_dir():
            return f"list_files 失败：「{folder.name}」是文件不是文件夹，读内容用 read_file"
        self._begin(run, f"看文件夹「{folder.name}」", d.think)
        try:
            return listing(folder, str(d.args.get("pattern") or "").strip())
        except OSError as e:
            return f"list_files 失败：打不开「{folder.name}」（{e.strerror or e}）"

    def _read_local(self, run, d) -> str:
        p, why = checked(str(d.args.get("path") or ""))
        if p is None:
            return f"read_file 失败：{why}"
        if p.is_dir():
            return f"read_file 失败：「{p.name}」是文件夹，看里面有什么用 list_files"
        self._begin(run, f"读文件「{p.name}」", d.think)
        if p.suffix.lower() in IMAGE_SUFFIXES:
            if self.see is None:
                return "read_file 失败：没接上模型，看不了图片。照实告诉用户"
            said = self.see(p.read_bytes(), str(d.args.get("ask") or ""))
            if not said:
                return "read_file 失败：模型没看出这张图（可能连不上模型，或者这个模型看不了图）。照实告诉用户"
            return f"看了图片「{p}」：\n{planner.as_data(said)}"
        try:
            start, count = int(d.args.get("from") or 1), int(d.args.get("lines") or PAGE_LINES)
        except (TypeError, ValueError):
            return "read_file 失败：from、lines 要写数字"
        return page_of(p, start, count)


@tool("list_files")
def _do_list_files(rt, c: Turn) -> None:
    c.done.append(rt._list_folder(c.run, c.d))


@tool("read_file")
def _do_read_file(rt, c: Turn) -> None:
    c.done.append(rt._read_local(c.run, c.d))
