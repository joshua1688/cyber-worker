"""读画面的工具（find / extract / wait_for）：参数写法的硬规矩。"""

from __future__ import annotations

import ast
import re

from cyber_worker.engine.planner.checks import form
from cyber_worker.engine.planner.situation import FILES_AT_ONCE, Rejected, Situation

# save_file 能存的（和 automation/documents.WRITABLE 一样）
SAVE_KINDS = (".docx", ".xlsx", ".csv", ".txt", ".md", ".srt", ".vtt", ".ass", ".lrc", ".ics", ".vcf", ".html", ".json", ".xml",
              ".yaml", ".tsv", ".log", ".ini", ".py", ".js", ".css", ".sql", ".sh", ".bat")
# convert_files 能做成的（和 automation/file_convert.TARGETS 一样）
CONVERT_KINDS = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".mp3", ".m4a", ".wav", ".zip")
MOVES_MAX = 300  # move_files 一次最多几个


@form("find")
def _find_form(tool: str, args: dict, s: Situation) -> dict:
    if not any(str(args.get(k) or "").strip() for k in ("text", "pattern", "role")):
        raise Rejected("find 要写 text（要找的字）、pattern（正则，一次找一批）或 role（某一类控件）")
    if args.get("pattern"):
        try:
            re.compile(str(args["pattern"]))
        except re.error as e:
            raise Rejected(f"pattern 不是有效的正则：{e}") from e
    return args


@form("extract")
def _extract_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("query") or "").strip():
        raise Rejected("extract 要写 query：要从这一页里挑出什么")
    return args


@form("wait_for")
def _wait_for_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("text") or "").strip() and args.get("state") != "load":
        raise Rejected("wait_for 要写 text（等哪段字出现 / 消失）；等网页加载完写 state: \"load\"")
    return args


_TOLD_PATH = re.compile(r"(?:~|/Users|/home|[A-Za-z]:[\\/])[^\s，。；、：？！「」\"'（）]*\.[A-Za-z0-9]{1,5}(?![A-Za-z0-9.])")


def _paths_told(s: Situation) -> list[str]:
    """用户的话里写着的文件路径（还没读过任何文件时才用）。"""
    if any(x.startswith(("读了", "看了图片", "听了")) for x in s.done):
        return []
    return list(dict.fromkeys(_TOLD_PATH.findall(" ".join([s.task, *s.steers]))))[:FILES_AT_ONCE]


@form("list_files", "read_file")
def _local_file_form(tool: str, args: dict, s: Situation) -> dict:
    if tool == "read_file":
        search = {k: args[k] for k in ("find", "kind", "days", "where") if args.get(k)}
        if search and not (args.get("path") or args.get("paths")):
            return search
        args = {k: v for k, v in args.items() if k not in ("find", "kind", "days", "where")}  # 路径都有了，不用找
    if (paths := args.get("paths")) and tool == "read_file":
        paths = [paths] if isinstance(paths, str) else paths
        if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
            raise Rejected("paths 写成一串完整路径：[\"…/a.jpg\", \"…/b.jpg\"]")
        if len(paths) > FILES_AT_ONCE:
            raise Rejected(f"paths 一次最多 {FILES_AT_ONCE} 个，分几次读")
        return {**args, "paths": paths}
    if not str(args.get("path") or "").strip() and tool == "read_file" and (told := _paths_told(s)):  # 忘了写：用户说的就是这几个
        return {**args, "path": told[0]} if len(told) == 1 else {**args, "paths": told}
    if not str(args.get("path") or "").strip():
        raise Rejected(f"{tool} 要写 path：完整路径（工具结果、清单里写着的照抄）")
    return args


def _replace_form(args: dict, source: str, name: str) -> dict:
    """照一份文件换几处字另存：换什么要写清楚，后缀和原来的一样。"""
    pairs, moves = args.get("replace"), args.get("shift")
    if moves is not None:
        if not source.lower().endswith(SUBTITLES) or pairs:
            raise Rejected("shift 只挪字幕（.srt .vtt .ass .lrc）的时间，不和 replace 一起写：还要改字就挪完再改一次")
        if not isinstance(moves, list) or not moves or not all(
                isinstance(x, dict) and isinstance(x.get("by"), int | float) for x in moves):
            raise Rejected("shift 写成 [{\"from\": \"0:10:00\", \"by\": -1.8}]：by 是挪几秒，正的往后、负的往前；"
                           "整份都挪不写 from")
    elif not isinstance(pairs, list) or not pairs or not all(
            isinstance(p, dict) and str(p.get("old") or "") and p.get("new") is not None for p in pairs):
        raise Rejected("照着 from 那份改要写 replace：[{\"old\": 原来的字，照文件里抄, \"new\": 换成什么}]")
    kind = "." + source.rsplit(".", 1)[-1].lower()
    if kind == ".pdf":
        raise Rejected("PDF 里的字换不了：先把内容读出来，用 save_file 写成新的 Word")
    name = name or source.rsplit("/", 1)[-1]
    if not name.lower().endswith(kind):
        raise Rejected(f"改完还是 {kind} 文件，name 的后缀要一样")
    return {**args, "name": name}


SUBTITLES = (".srt", ".vtt", ".ass", ".lrc")


@form("save_file")
def _save_form(tool: str, args: dict, s: Situation) -> dict:
    name = str(args.get("name") or "").strip()
    if source := str(args.get("from") or "").strip():
        return _replace_form(args, source, name)
    if not name.lower().endswith(SAVE_KINDS):
        raise Rejected(f"save_file 的 name 要带后缀，能存的有 {' '.join(SAVE_KINDS)}")
    rows = args.get("rows")
    if rows is not None and not (isinstance(rows, list) and all(isinstance(r, list) for r in rows)):
        raise Rejected("rows 写成一行一个数组：[[\"商品\", \"数量\"], [\"拿铁\", \"3\"]]")
    if not str(args.get("text") or "").strip() and not rows:
        raise Rejected("save_file 要写内容：文字写 text，表格写 rows")
    if name.lower().endswith(".py"):
        try:
            ast.parse(str(args.get("text") or ""))
        except SyntaxError as e:
            raise Rejected(f"这个脚本跑不起来：第 {e.lineno} 行语法不对（{e.msg}）：{(e.text or '').strip()[:80]}") from e
    return args


@form("convert_files")
def _convert_form(tool: str, args: dict, s: Situation) -> dict:
    files, name = args.get("files"), str(args.get("name") or "").strip().lower()
    if not isinstance(files, list) or not files or not all(str(f or "").strip() for f in files):
        raise Rejected("convert_files 要写 files：图片、PDF、视频、录音、压缩包的完整路径，按顺序")
    if not name and all(str(f).strip().lower().endswith(".zip") for f in files):  # 解压：不用起名字
        return args
    if not name.endswith(CONVERT_KINDS):
        raise Rejected(f"convert_files 的 name 要带后缀，能做成的有 {' '.join(CONVERT_KINDS)}")
    if args.get("pages") and len(files) > 1 and name.endswith(".pdf"):
        raise Rejected("pages 只能挑一个 PDF 的页：先把那几页单独存出来，再合并")
    for key in ("width", "height", "max_kb", "columns"):
        if args.get(key) is not None and (not isinstance(args[key], int | float) or args[key] <= 0):
            raise Rejected(f"{key} 要写大于 0 的数")
    return args


@form("move_files")
def _move_form(tool: str, args: dict, s: Situation) -> dict:
    moves = args.get("moves")
    if not str(args.get("folder") or "").strip() or not isinstance(moves, list) or not moves:
        raise Rejected("move_files 要写 folder（完整路径）和 moves（[{from, to}, …]）")
    if len(moves) > MOVES_MAX:
        raise Rejected(f"一次最多动 {MOVES_MAX} 个，分几次")
    if not all(isinstance(m, dict) and str(m.get("from") or "").strip() and str(m.get("to") or "").strip() for m in moves):
        raise Rejected("moves 每一条都要写 from 和 to")
    return args
