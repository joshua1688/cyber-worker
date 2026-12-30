"""派活时附给智能体的几句交代，和从它的回答里取出每个文件改了什么。"""

from __future__ import annotations

import re

MARK = "【改动说明】"
RULES = f"""

———
几条约定：
- 有几种做法、选哪种要用户拿主意时，先别动手：把方案一条条列出来，每条一句理由，标出你推荐哪个，等回话。
- 只做上面说的事，不顺手改别的。没让提交就不提交、不推送。
- 改过文件的话，回答最后单独写一行「{MARK}」，下面一个文件一行，写成「文件路径：改了什么」，\
用用户的语言说大白话，不超过 15 个字。没改文件就不写这段。"""
_ROW = re.compile(r"^[\s\-*•]*`?([^`：:]+?)`?\s*[：:]\s*(.+?)\s*$")
NOTE_MAX = 40


def brief(task: str) -> str:
    return task + RULES


def split(text: str) -> tuple[str, dict[str, str]]:
    """(给人看的回答, {文件路径: 一句话})。"""
    said, mark, tail = text.rpartition(MARK)
    if not mark:
        return text.strip(), {}
    notes = {}
    for line in tail.splitlines():
        if m := _ROW.match(line.replace("**", "")):
            notes[m.group(1).strip()] = m.group(2)[:NOTE_MAX]
    return said.rstrip(" \n*#-—").strip(), notes


def note_for(path: str, notes: dict[str, str]) -> str:
    """它写的路径可能是完整的、也可能只有文件名。"""
    for given, note in notes.items():
        if given == path or given.endswith("/" + path) or path.endswith("/" + given.lstrip("./")):
            return note
    return ""
