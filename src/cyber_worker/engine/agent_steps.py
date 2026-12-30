"""智能体做的一步写成一句大白话：任务卡和直播窗里的「终端」共用。"""

from __future__ import annotations

import re
from pathlib import Path

from cyber_worker.engine import command_words
from cyber_worker.engine.ports.agents import ToolStep

TITLE_MAX = 60
VERBS = {"read": "看", "edit": "改", "delete": "删", "move": "移动", "search": "找", "execute": "运行", "fetch": "上网查",
         "think": "想", "switch_mode": "换个做法", "other": "处理"}
PLAIN = {"read": "看文件", "edit": "改文件", "delete": "删文件", "move": "移动文件", "search": "在文件里找",
         "execute": "运行命令", "fetch": "上网查资料", "think": "想办法", "switch_mode": "定方案", "other": "干活"}
_HAN = re.compile(r"[\u4e00-\u9fff]")


def words(step: ToolStep) -> str:
    """一步写成一句大白话：它自己有中文说明就用它的，否则按做的是哪类事 + 文件名 / 命令。"""
    if _HAN.search(step.note):
        return step.note[:TITLE_MAX]
    names = list(dict.fromkeys(Path(p).name for p in step.paths if p))
    if names and step.kind in ("read", "edit", "delete", "move"):
        return f"{VERBS[step.kind]} {'、'.join(names[:2])}" + (f" 等 {len(names)} 个" if len(names) > 2 else "")
    if step.command:
        return command_words.plain(step.command)
    if _HAN.search(step.title):
        return step.title[:TITLE_MAX]
    return PLAIN.get(step.kind, PLAIN["other"])
