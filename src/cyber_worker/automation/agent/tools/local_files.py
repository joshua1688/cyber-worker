"""用户的文件：看文件夹、读（list_files、read_file），存成文件（save_file），图片和 PDF 转换（convert_files），
搬和改名（move_files）。

只读主文件夹和另外的盘里看得见的东西（user_places），
只在主文件夹里存、搬：隐藏文件夹、配置 / 数据库 / 密钥这类不读（规矩和发文件 attach 同一套）。
文本、Word、Excel、PDF 按行号分页交回，图片和扫描的 PDF 交给模型照问的看，其他二进制只说是什么、多大。
存和搬都不盖掉已有的文件；搬走软件自己的操作命令（doc.move），聊天里那张卡片能一键撤销。
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from cyber_worker.automation import (
    archives,
    doc_replace,
    documents,
    file_convert,
    json_table,
    subtitle_shift,
    table_pivot,
    table_query,
    user_places,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.tools import file_kinds, find_files
from cyber_worker.automation.agent.tools.attach import SECRET_SUFFIXES, attach
from cyber_worker.engine import planner
from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.today import written_days
from cyber_worker.engine.units import file_size
from cyber_worker.engine.voice import grounded
from cyber_worker.engine.voice.article_numbers import unsourced_laws
from cyber_worker.engine.weekday import wrong_days

ENTRIES_MAX = 200  # list_files 一次最多列几项
WALK_MAX = 20000  # 带 pattern 往下找时最多看多少项（防止在很大的文件夹里走太久）
PAGE_LINES = 400  # read_file 一次最多给几行
CHARS_MAX = 24000  # read_file 一次最多给多少字；只有一行也一样（整段文字稿常常就是一行，截短了后面永远读不到）
JSON_MAX = 2 * 1024 * 1024  # 这么大以内的 JSON 排成多行再读（一整行的 JSON 分不了页）
TABLE_ROWS = 12  # 表格有这么多行：提醒算数交给程序
CHANGED_SHOWN = 8  # 改完把改动后的几行带回来
SEEN_MAX = 3000    # 核对稿子时带上多少看到过的字
WRITTEN_MIN = 120  # 稿子有这么多字才核对有没有替用户编事
PROSE = (".docx", ".txt", ".md")
SNIFF = 8192  # 看开头这么多字节判断是不是文本
TWIN_MAX = 50 * 1024 * 1024  # 这么大以内的文件才比内容是不是一样
SEEN_AS_IS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
IMAGE_SUFFIXES = file_convert.PICTURES


def checked(path: str, home: Path | None = None) -> tuple[Path | None, str]:
    """能不能读：能回 (绝对路径, "")，不能回 (None, 一句原因)。相对路径按工作室的目录算。"""
    home = (home or Path.home()).resolve()
    raw = str(path or "").strip()
    if not raw:
        return None, "没写路径"
    try:
        p = Path(raw).expanduser().resolve()
        inside = user_places.within(p, home)
    except (OSError, ValueError):
        inside = None
    if inside is None:
        return None, f"「{raw}」是系统放东西的地方，或者那个盘没接上，不读"
    if any(part.startswith(".") for part in inside.parts):
        return None, f"「{p.name}」在隐藏文件夹里或是隐藏文件，不读"
    if p.suffix.lower() in SECRET_SUFFIXES:
        return None, f"「{p.name}」是配置 / 数据库 / 密钥这类文件，不读"
    if not p.exists():
        return None, f"「{raw}」不存在（路径不对？先用 read_file 看上一层文件夹里有什么）"
    return p, ""


def untouchable(p: Path, home: Path | None = None) -> str:
    """不能往这里存、也不能搬它的原因；能动回空。快捷方式按它自己在哪算，不按它指着谁。"""
    home = (home or Path.home()).resolve()
    try:
        inside = (p.parent.resolve() / p.name).relative_to(home)
    except (OSError, ValueError):
        return "不在主文件夹里"
    own = Path.cwd().resolve()  # 软件自己的文件夹：动了它的数据软件会坏
    if own != home and own.is_relative_to(home) and (p.parent.resolve() / p.name).is_relative_to(own):
        return "是这个软件自己的文件"
    if any(part.startswith(".") for part in inside.parts):
        return "是隐藏文件，或者在隐藏文件夹里"
    if len(inside.parts) < 2 or inside.parts[0] in ("Library", "AppData"):
        return "是系统用的文件夹"
    return "是配置 / 数据库 / 密钥这类文件" if p.suffix.lower() in SECRET_SUFFIXES else ""


def _taken(p: Path) -> str:
    """照片是什么时候拍的（照片自己记着的，和存到电脑上的时间常常不是一天）。"""
    if p.suffix.lower() not in (".jpg", ".jpeg", ".heic"):
        return ""
    try:
        from PIL import Image
        file_convert.know_heic(p)
        with Image.open(p) as im:
            raw = im.getexif().get_ifd(0x8769).get(0x9003) or ""
        return "，拍于 " + datetime.strptime(str(raw), "%Y:%m:%d %H:%M:%S").strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, SyntaxError):
        return "，照片里没记拍摄时间，这是文件的时间"


def twins(files: list[Path]) -> dict[Path, str]:
    """内容一模一样的：后一份 → 前一份的名字。大小一样的才读内容比。"""
    by_size: dict[int, list[Path]] = defaultdict(list)
    for p in files:
        try:
            if p.is_file() and 0 < (n := p.stat().st_size) <= TWIN_MAX:
                by_size[n].append(p)
        except OSError:
            continue
    out: dict[Path, str] = {}
    for same in by_size.values():
        first: dict[str, Path] = {}
        for p in sorted(same, key=lambda p: (len(p.name), p.name)) if len(same) > 1 else ():
            try:
                with p.open("rb") as f:
                    key = hashlib.file_digest(f, "sha256").hexdigest()
            except OSError:
                continue
            if key in first:
                out[p] = first[key].name
            else:
                first[key] = p
    return out


def _when(p: Path) -> str:
    try:
        return datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return ""


def _entry(p: Path, base: Path, twin: str = "") -> str:
    rel = p.relative_to(base).as_posix()
    if p.is_dir():
        return f"- {rel}/"
    try:
        size = file_size(p.stat().st_size)
    except OSError:
        size = "?"
    return f"- {rel}（{size}，{_when(p)}{_taken(p)}{f'，和「{twin}」内容一模一样' if twin else ''}）"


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
    same = twins(found[:ENTRIES_MAX])
    lines = [_entry(p, folder, same.get(p, "")) for p in found[:ENTRIES_MAX]]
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


JSON_NOTE = ("\n（json 里的记录已经摊成表，一单几样的占几行、整单的金额只写在第一行；"
             "没列完的用 calc 写 file 算。要改这个文件、要看别的部分，写 from: 1 读原文）")


def page_of(p: Path, start: int = 1, count: int = PAGE_LINES) -> str:
    """一个文件从第 start 行起的一页，带行号；读不出字的回一句说明。"""
    if p.suffix.lower() in documents.READABLE:
        try:
            return _page(p, documents.lines_of(p), start, count)
        except ValueError as e:
            return f"读不了：{e}"
    try:
        with p.open("rb") as f:
            head = f.read(SNIFF)
    except OSError as e:
        return f"读不了「{p.name}」：{e.strerror or e}"
    enc = _encoding(head)
    if enc is None:
        return f"「{p.name}」不是文本文件（{p.suffix or '没有扩展名'}，{file_size(p.stat().st_size)}），read_file 读不了它的内容"
    return _page(p, _lines(p, enc), start, count)


def _page(p: Path, lines: list[str], start: int, count: int) -> str:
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
        if len(line) > CHARS_MAX:
            line = line[:CHARS_MAX] + f"……（这行还有 {len(line) - CHARS_MAX} 字）"
        row = f"{i + 1}\t{line}"
        if out and used + len(row) > CHARS_MAX:
            break
        out.append(row)
        used += len(row) + 1
        end = i + 1
    more = f"\n（还有 {total - end} 行：接着读写 from: {end + 1}）" if end < total else ""
    return f"读了「{p}」第 {start}–{end} 行（共 {total} 行）：\n" + planner.as_data("\n".join(out)) + more


def _made(p: Path) -> str:
    """做好的一个文件多大：图片说几乘几，PDF 说几页。"""
    size = file_size(p.stat().st_size)
    if p.suffix.lower() == ".pdf":
        import pypdfium2
        with pypdfium2.PdfDocument(str(p)) as book:
            return f"{p.name}（{len(book)} 页，{size}）"
    if p.suffix.lower() not in IMAGE_SUFFIXES:
        return f"{p.name}（{size}）"
    from PIL import Image
    with Image.open(p) as im:
        return f"{p.name}（{im.width}×{im.height}，{size}）"


def _stamp(path: Path) -> tuple[int, int]:
    """文件现在的样子（修改时间，大小）：和存完时一样就是没人动过。"""
    st = path.stat()
    return st.st_mtime_ns, st.st_size


class LocalFileTools:
    """LiveRunner 的一部分：see 由工作室接上（模型看一张图，回答一段话），读图片文件时用。"""
    see: Callable[[bytes, str], str] | None = None
    _begin: Callable[..., Any]
    _check: Callable[[], None]
    _app_tool: Callable[..., str]

    def _list_folder(self, run, d) -> str:
        folder, why = checked(str(d.args.get("path") or ""))
        if folder is None:
            return f"read_file 失败：{why}"
        if not folder.is_dir():
            return f"read_file 失败：「{folder.name}」是文件不是文件夹，去掉 pattern 再读"
        self._begin(run, f"看文件夹「{folder.name}」", d.think)
        try:
            return listing(folder, str(d.args.get("pattern") or "").strip())
        except OSError as e:
            return f"read_file 失败：打不开「{folder.name}」（{e.strerror or e}）"

    def _read_local(self, run, d) -> str:
        if find_files.on_phone(str(d.args.get("path") or "")):
            return find_files.read_phone(self, run, d)
        if inner := archives.split(str(d.args.get("path") or "")):  # 压缩包里的一个文件
            return self._read_packed(run, d, *inner)
        p, why = checked(str(d.args.get("path") or ""))
        if p is None:
            return f"read_file 失败：{why}"
        if p.is_dir():
            return self._list_folder(run, d)
        return self._read_one(run, d, p)

    def _read_packed(self, run, d, box: Path, name: str) -> str:
        p, why = checked(str(box))
        if p is None or Path(name).suffix.lower() in SECRET_SUFFIXES:
            return f"read_file 失败：{why or f'「{name}」是配置 / 数据库 / 密钥这类文件，不读'}"
        try:
            with archives.member(p, name) as out:
                return self._read_one(run, d, out).replace(str(out), f"{box}/{name}")
        except ValueError as e:
            return f"read_file 失败：{e}"

    def _read_one(self, run, d, p: Path) -> str:
        self._begin(run, f"读文件「{p.name}」", d.think)
        if p.suffix.lower() in IMAGE_SUFFIXES:
            if self.see is None:
                return "read_file 失败：没接上模型，看不了图片。照实告诉用户"
            try:  # 模型只认常见的几种：苹果手机的 HEIC 这类先转成 JPG
                shot = p.read_bytes() if p.suffix.lower() in SEEN_AS_IS else file_convert.as_jpeg(p)
            except (OSError, ValueError):
                return f"read_file 失败：「{p.name}」打不开，图可能坏了"
            codes = file_kinds.codes_in(shot)
            said = self.see(shot, str(d.args.get("ask") or "")) or codes
            if not said:
                return "read_file 失败：模型没看出这张图（可能连不上模型，或者这个模型看不了图）。照实告诉用户"
            return f"看了图片「{p}」：\n{planner.as_data(said if said == codes else said + codes)}"
        if p.suffix.lower() in archives.KINDS:
            return file_kinds.packed(p)
        try:
            start, count = int(d.args.get("from") or 1), int(d.args.get("lines") or PAGE_LINES)
        except (TypeError, ValueError):
            return "read_file 失败：from、lines 要写数字"
        if p.suffix.lower() in file_kinds.SOUND:
            note, lines = file_kinds.heard(p, getattr(self, "speech", None))
            return f"{note}\n{_page(p, lines, start, count)}" if lines else note
        if p.suffix.lower() in documents.PDF and (scan := self._read_scan(p, max(1, start), str(d.args.get("ask") or ""))):
            return scan
        rows = json_table.lines_of(p) if p.suffix.lower() in json_table.SUFFIXES and not d.args.get("from") else []
        said = _page(p, rows, 1, count) + JSON_NOTE if rows else page_of(p, start, count)
        sheet = bool(rows) or p.suffix.lower() in table_query.KINDS
        if not sheet and start <= 1 and (days := written_days(said.split("\n", 1)[-1], datetime.now().date())):
            said += "\n" + days
        if run is not None and sheet and p not in run.tables:
            run.tables.append(p)
        if sheet and said.count("\n") >= TABLE_ROWS:
            said += "\n（要按条件筛、分组、合计：用 calc 写 file，程序照文件算，别抄数）"
        return said


    def _read_several(self, run, d) -> str:
        """几个文件一次读完：同一个 ask 看每一张图。字多到装不下就停，说清楚哪几个没读。"""
        paths = [str(p) for p in d.args["paths"]]
        got: list[str] = []
        for n, path in enumerate(paths):
            if sum(len(x) for x in got) >= CHARS_MAX:
                got.append(f"内容太长，还有 {len(paths) - n} 个没读：{'、'.join(Path(p).name for p in paths[n:])}")
                break
            self._check()
            rest = {k: v for k, v in d.args.items() if k not in ("paths", "path")}
            got.append(self._read_local(run, replace(d, args={**rest, "path": path})))
        return "\n".join(got)

    def _read_scan(self, p: Path, start: int, ask: str) -> str:
        """扫描出来的 PDF（整份没有字）：从第 start 页起看几页图；有字的、打不开的返回空，照平常读。"""
        try:
            if documents.lines_of(p) or self.see is None:
                return ""
            shots, total = documents.pages_as_images(p, start)
        except ValueError:
            return ""
        ask = ask or "把这一页上的字照原样抄下来"
        said = [f"第 {n} 页：{self.see(shot, ask) or '没看出来'}" for n, shot in enumerate(shots, start)]
        end = start - 1 + len(shots)
        if not shots:
            return f"「{p.name}」只有 {total} 页，没有第 {start} 页"
        left = f"还有 {total - end} 页没看：接着看写 from: {end + 1}" if total > end else "看完了"
        more = f"\n（一共 {total} 页，{left}）"
        return f"「{p}」是扫描的图，看到的是：\n{planner.as_data(chr(10).join(said))}{more}"

    def _save_local(self, run, d) -> str:
        if d.args.get("from"):
            return self._save_replaced(run, d)
        name = str(d.args.get("name") or "").strip()
        folder = Path(str(d.args.get("folder") or "~/Downloads").strip()).expanduser()
        target = folder / Path(name).name
        if why := untouchable(target):
            return f"save_file 失败：「{target}」{why}，换个文件夹"
        if folder.exists() and not folder.is_dir():
            return f"save_file 失败：「{folder}」不是文件夹"
        self._begin(run, f"存成「{target.name}」", d.think)
        saved = run.saved_files if run is not None else {}
        again = target.exists() and saved.get(target) == _stamp(target)  # 这件事里自己刚存的、没人动过：换成新的一版
        path = documents.free_name(target)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            documents.write(path, str(d.args.get("text") or ""), d.args.get("rows") or [])
            if again:  # 写成了才换，写到一半出错旧的还在
                path.replace(target)
                path = target
            saved[path] = _stamp(path)
        except (OSError, ValueError) as e:
            return f"save_file 失败：存不了「{target.name}」（{getattr(e, 'strerror', None) or e}）"
        target = path
        attach(self, run, [str(target)])
        rows = d.args.get("rows") or []
        size = f"{len(rows) - 1} 行，不算表头，" if len(rows) > 1 else ""
        size += file_size(target.stat().st_size)
        swapped = "换掉了这件事里刚才存的那一版，" if again else ""
        untried = "。脚本没试跑过，交差时照实说，教他怎么运行" if target.suffix.lower() in documents.CODE else ""
        return f"存好了：{target}（{size}），{swapped}聊天里已经放上能点开的卡片{self._left_out(run, rows)}{untried}"

    def _save_replaced(self, run, d) -> str:
        """照一份文件换几处字（字幕还能整段挪时间），另存一份。"""
        a = d.args
        source, why = checked(str(a["from"]))
        if source is None or source.is_dir():
            return f"save_file 失败：{why or 'from 要写到具体的文件'}"
        folder = Path(str(a.get("folder") or "").strip()).expanduser() if a.get("folder") else source.parent
        if not a.get("folder") and untouchable(source):  # 聊天软件收到的，U 盘里的：原件不动，改好的放「下载」
            folder = Path("~/Downloads").expanduser()
        target = folder / Path(str(a.get("name") or source.name)).name
        if why := untouchable(target):
            return f"save_file 失败：「{target}」{why}，换个文件夹"
        moves = a.get("shift")
        self._begin(run, f"挪「{source.name}」的时间" if moves else f"改「{source.name}」里的字", d.think)
        pairs = [(str(p["old"]), str(p["new"])) for p in a.get("replace") or []]
        try:
            folder.mkdir(parents=True, exist_ok=True)
            saved = run.saved_files if run is not None else {}
            again = target.exists() and saved.get(target) == _stamp(target)  # 自己刚存的、没人动过：换成新的一版
            path = documents.free_name(target)
            moved = subtitle_shift.save(source, path, moves) if moves else ""
            counts = [1] if moves else doc_replace.replace(source, path, pairs)
            if again and any(counts):
                path.replace(target)
            target = target if again else path
            if any(counts):
                saved[target] = _stamp(target)
        except (OSError, ValueError) as e:
            return f"save_file 失败：{getattr(e, 'strerror', None) or e}"
        said = "；".join(f"「{old}」换了 {n} 处" if n else f"「{old}」没找到，没换"
                        for (old, _), n in zip(pairs, counts, strict=True)) if pairs else moved
        if not any(counts):
            cells = "读出来的制表符是两格的分界，old 只写一格里的字。" if any("\t" in old for old, _ in pairs) else ""
            return f"save_file 失败：{said}。{cells}用 read_file 看看文件里到底怎么写的"
        attach(self, run, [str(target)])
        lines = self._lines_now(target)
        now = list(dict.fromkeys(x.strip()[:80] for x in lines for _, new in pairs if new and new in x))[:CHANGED_SHOWN]
        now_text = f"现在是这样，不用再读一遍：\n{planner.as_data(chr(10).join(now))}\n" if now else ""
        still = "".join(f"别处还写着「{word}」、没改：{'；'.join(x[:60] for x in rows[:3])}。在回答里告诉用户，问要不要一起改。"
                        for word, rows in doc_replace.leftovers(lines, pairs))
        kept = "换掉了这件事里刚才存的那一版" if again else "原来的没动"
        return (f"改好另存了：{target}（{file_size(target.stat().st_size)}），{kept}。{said}。{now_text}{still}"
                "聊天里已经放上能点开的卡片")

    @staticmethod
    def _lines_now(path: Path) -> list[str]:
        try:
            office = path.suffix.lower() in documents.READABLE
            return documents.lines_of(path) if office else doc_replace.text_of(path)[0].splitlines()
        except (OSError, ValueError):  # 读不成行的只是少一句提醒
            return []

    @staticmethod
    def _left_out(run, rows: list) -> str:
        """新表和这件事里读过的原表对一遍：有整行没进来的，说出来。"""
        for path in (run.tables if run is not None and len(rows) > 1 else []):
            if gone := table_query.left_out(path, rows):
                shown = "；".join(gone[:table_query.LEFT_SHOWN])
                return (f"。原表「{path.name}」里有 {len(gone)} 行没进这一份：{shown}。有意去掉的不用管；"
                        "拿不准的不能丢，要留在表里、旁边标清楚为什么拿不准，重新存一份完整的")
        return ""

    def _convert_local(self, run, d) -> str:
        a = d.args
        sources = []
        for one in a.get("files") or []:
            p, why = checked(str(one))
            if p is None:
                return f"convert_files 失败：{why}"
            if why := file_kinds.cannot_make(p, str(a.get("name") or "")):
                return f"convert_files 失败：{why}"
            sources.append(p)
        folder = Path(str(a.get("folder") or "").strip()).expanduser() if a.get("folder") else sources[0].parent
        target = folder / Path(str(a.get("name") or "").strip()).name
        if why := untouchable(target):
            return f"convert_files 失败：「{target}」{why}，换个文件夹"
        self._begin(run, f"做成「{target.name}」" if a.get("name") else f"解开「{sources[0].name}」", d.think)
        try:
            if not a.get("name"):
                rooms = [archives.unpack(p, folder) for p in sources]
                return "解开了：" + "；".join(f"{n} 个文件在 {room}" for room, n in rooms) + "。压缩包没动"
            folder.mkdir(parents=True, exist_ok=True)
            made = file_convert.convert(sources, target, str(a.get("pages") or ""), int(a.get("width") or 0),
                                        int(a.get("height") or 0), float(a.get("max_kb") or 0),
                                        int(a.get("columns") or 0), str(a.get("mark") or "").strip())
        except (OSError, ValueError) as e:
            return f"convert_files 失败：{getattr(e, 'strerror', None) or e}"
        attach(self, run, [str(p) for p in made])
        said = "；".join(_made(p) for p in made[:20])
        big = [p.name for p in made if a.get("max_kb") and p.stat().st_size > float(a["max_kb"]) * 1024]
        note = f"。压不到 {a['max_kb']} KB 的：{'、'.join(big)}，再小就糊了，照实告诉用户（宽高写小一点还能再压）" if big else ""
        return f"做好了 {len(made)} 个，在 {folder}：{said}{note}。原来的文件没动，聊天里已经放上能点开的卡片"

    def _move_local(self, run, d) -> str:
        self._begin(run, f"整理「{Path(str(d.args.get('folder') or '')).name}」", d.think)
        said = self._app_tool(run, "app_do", {"action": "doc.move", "args": d.args})
        return said.replace("app_do 失败", "move_files 失败", 1)


def _written_for_user(rt, c: Turn) -> list[str]:
    """凭用户几句话写成的稿子：替他编了哪些具体的事。查过网的只看用他的口气写的（信、申请），网页里写着的不算编。"""
    text, run = str(c.args.get("text") or ""), c.run
    check = getattr(rt, "unsaid", None)
    if check is None or len(text) < WRITTEN_MIN or Path(str(c.args.get("name") or "")).suffix.lower() not in PROSE \
            or (run.sources.items and "我" not in text) or any(x.startswith(("读了", "看了", "听了")) for x in c.done):
        return []
    said = "\n".join([run.text, *(x.get("you", "") for x in getattr(run, "talk", ())), *c.task.steers])
    if c.task.viewed:  # 旁边开着的窗口也会被看到，不等于稿子照着它写：一并当依据给，照样核对
        said += "\n\n屏幕上看到过的（也算有依据）：\n" + "\n".join(c.task.viewed)[-SEEN_MAX:]
    try:
        return [x for x in check(said, text) if not grounded.backed(x, (s.text for s in run.sources.items))]
    except (LLMError, LLMUnavailable, LLMTooLong):
        return []


@tool("save_file")
def _do_save_file(rt, c: Turn) -> None:
    st, a = c.task, c.args
    written = "\n".join([str(a.get("text") or ""), *("  ".join(map(str, r)) for r in a.get("rows") or [] if isinstance(r, list))])
    if (wrong := wrong_days(written, "\n".join([*st.done, *st.viewed]))) and st.first("file_weekday"):
        c.done.append(f"还没存：{'；'.join(wrong)}。对着日历把年份、日子、星期都改对（别的日子是照它推的也重算），再存一次")
        return
    rows, tables = a.get("rows") or [], getattr(c.run, "tables", None) or []
    known = "\n".join([c.run.text, *st.done, *st.viewed])
    sources = getattr(getattr(c.run, "sources", None), "items", None) or []
    laws = unsourced_laws(written, "\n".join([known, *(f"{s.title} {s.text}" for s in sources)]))
    if laws and st.first("file_laws"):
        c.done.append(f"还没存：稿子里的《{'》《'.join(laws)}》是凭记忆写的，法规会改名、废止。"
                      "先用 web_search 一次查清现行的叫什么、"
                      "有没有写到这件事，照查到的改；查不到就不点名，写「国家有关规定」。改好再存一次")
        return
    odd = table_pivot.made_up(rows, tables, known) if tables and len(rows) > 1 else []
    if odd and st.first("file_numbers"):
        c.done.append(f"还没存：表里有 {len(odd)} 个数在原表和算出来的结果里都没有"
                      f"（{'、'.join(odd[:6])}……），像是心算的。"
                      "用 calc 写 file、by、across（要按月就写「日期:月」）、of、save，程序算好直接存成文件")
        return
    said = rt._save_local(c.run, c.d)
    if said.startswith("存好了") and (invented := _written_for_user(rt, c)):
        said += (f"。稿子里这几处是你替用户编的，他没说过：「{'」「'.join(invented)}」。交差时一处处列给他，"
                 "请他换成真的或者删掉（你从记忆里知道是真的不用列）")
    if odd:
        said += f"。注意：里面有 {len(odd)} 个数没有来历（{'、'.join(odd[:6])}……），交差时要照实告诉用户"
    c.done.append(said)


@tool("convert_files")
def _do_convert_files(rt, c: Turn) -> None:
    c.done.append(rt._convert_local(c.run, c.d))


@tool("move_files")
def _do_move_files(rt, c: Turn) -> None:
    c.done.append(rt._move_local(c.run, c.d))


@tool("list_files")
def _do_list_files(rt, c: Turn) -> None:
    c.done.append(rt._list_folder(c.run, c.d))


@tool("read_file")
def _do_read_file(rt, c: Turn) -> None:
    a = c.d.args
    said = "；".join([c.run.text, *c.steers])
    c.done.append(find_files.look(rt, c.run, c.d, said) if find_files.asked(a) else rt._read_several(c.run, c.d) if a.get("paths")
                  else rt._read_local(c.run, c.d))
