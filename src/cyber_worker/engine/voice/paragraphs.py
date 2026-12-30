"""长回答的分段：挤成一大段的，由程序拆开（不重问模型，字一个不改，只加换行）。

- 一行里挤着 1. 2. 3.：一点一行。
- 「怎么回：」「千万别说：」这种小节开头另起一段。
- 还是一整段的：在句末断开，每段差不多长。
已经分好行的、短的（平时一两句）不动。
"""

from __future__ import annotations

import re

LONG = 160         # 比这短的整段看得过来
SECTION = 60       # 离上一段开头这么近的「……：」不算新的小节（「直接说：「…」」是引出一句话）
PARAGRAPH = 120    # 一段写到这么长，下一个句末就换段
_END = r"[。！？!?…；;]"
_POINT = re.compile(r"(?<![\d.])([1-9]\d?)[.、)）](?!\d)\s*")
_LEAD = re.compile(rf"(?<={_END[:-1]}」”])(?=[^\s，。！？!?；;：:「」『』“”*\d]{{2,14}}：)")
_SENTENCE = re.compile(r"[^。！？!?…\n]+[。！？!?…]*[」”』）)]*")


def _points(line: str) -> str:
    """1. 2. 3. 按顺序挤在一行里：每一点另起一行。不成顺序的数字（版本号、日期）不算。"""
    found = list(_POINT.finditer(line))
    run: list[re.Match] = []
    for m in found:
        if int(m[1]) == len(run) + 1:
            run.append(m)
    if len(run) < 3:
        return line
    out, at = [], 0
    for m in run:
        out.append(line[at:m.start()].rstrip().rstrip("；;"))
        at = m.start()
    out.append(line[at:])
    return "\n".join(x for x in out if x)


def _sections(line: str) -> str:
    """「怎么办：」这种小节开头另起一段。"""
    out: list[str] = []
    for part in _LEAD.split(line):
        if out and (_quoted(out[-1]) or (len(out[-1]) < SECTION and not _POINT.match(out[-1]))):
            out[-1] += part
        else:
            out.append(part)
    return "\n\n".join(out)


def _quoted(text: str) -> bool:
    return text.count("「") > text.count("」") or text.count("“") > text.count("”")


def _cut(line: str) -> str:
    """一整段很长：句末断开。引号里的一句话不从中间断。"""
    out, now = [], ""
    for m in _SENTENCE.finditer(line):
        now += m[0]
        if len(now) >= PARAGRAPH and not _quoted(now):
            out.append(now.strip())
            now = ""
    if now.strip():
        if out and len(now) < PARAGRAPH / 3:  # 剩个尾巴：并进上一段
            out[-1] += now.rstrip()
        else:
            out.append(now.strip())
    return "\n\n".join(out)


def spread(text: str) -> str:
    """该分段的分好；代码块、表格里的不动。"""
    if len(text) < LONG or "```" in text:
        return text
    lines = []
    for line in text.split("\n"):
        if len(line) < LONG / 2 or line.lstrip().startswith(("|", ">", "#", "- ", "* ")):
            lines.append(line)
            continue
        pieces = _points(line).split("\n")
        whole = "\n".join(_sections(p) if len(p) > LONG / 2 else p for p in pieces)
        if "\n" not in whole and len(line) >= LONG * 1.5 and "".join(_SENTENCE.findall(line)) == line:
            whole = _cut(line)
        lines.append(whole)
    return "\n".join(lines)
