"""别的智能体请示时，哪些替用户同意、哪些要问他。

删东西、动指定文件夹以外的，不管怎么设都要问；其余按设置：都不问 / 只问命令 / 每次都问。
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from cyber_worker.engine import shell_risk
from cyber_worker.engine.ports.agents import PermissionAsk

NONE, COMMANDS, ALL = "none", "commands", "all"
POLICIES = {NONE: "都不问", COMMANDS: "只问命令", ALL: "每次问我"}
READS = {"read", "search", "fetch", "think"}
CHANGES = {"edit", "delete", "move"}
WRITERS = {"cp", "mv", "tee", "touch", "mkdir", "ln", "install", "rsync", "dd", "chmod", "chown", "sed", "truncate"}
GLOBAL = {"sudo", "doas", "defaults", "launchctl", "crontab", "systemsetup", "brew"}  # 改的是整台电脑
_REDIRECT = re.compile(r"(?<![0-9&=-])[0-9]?>>?\s*(?:'([^']+)'|\"([^\"]+)\"|([^\s;&|<>()]+))")
QUIET = ("/dev/",)


def why_ask(ask: PermissionAsk, policy: str, folder: Path) -> str:
    """要问用户的原因：remove / outside / command / change / choose；不用问返回空。"""
    step = ask.step
    if step.kind == "delete" or step.emptied or (step.command and shell_risk.removes(step.command)):
        return "remove"
    if step.kind in CHANGES and any(outside(p, folder) for p in step.paths):
        return "outside"
    if step.command and reaches_out(step.command, folder):
        return "outside"
    if step.kind == "switch_mode" or not any(o.kind.startswith("allow") for o in ask.options):
        return "choose"  # 问的不是「能不能做」，是「选哪个」
    if step.kind in READS or policy == NONE:
        return ""
    if step.command or step.kind == "execute":
        return "command"
    return "change" if policy == ALL else ""


def outside(path: str, folder: Path) -> bool:
    """路径不在这个文件夹里（系统的临时文件夹不算）。"""
    if not path or path.startswith(QUIET):
        return False
    p = Path(os.path.realpath(folder / Path(path).expanduser()))
    homes = [os.path.realpath(x) for x in (folder, tempfile.gettempdir(), "/tmp")]
    return not any(p.is_relative_to(h) for h in homes)


def reaches_out(command: str, folder: Path) -> bool:
    """命令会写到文件夹外面，或者改整台电脑。"""
    for m in _REDIRECT.finditer(command):
        if outside(next(g for g in m.groups() if g), folder):
            return True
    for words in shell_risk.segments(command):
        texts = [w for w, _ in words]
        name = texts[0].rsplit("/", 1)[-1]
        if name in GLOBAL:
            return True
        if name in ("sh", "bash", "zsh") and len(texts) > 2 and any("c" in x for x in texts[1:-1] if x[:1] == "-") \
                and reaches_out(texts[-1], folder):
            return True
        if name in WRITERS and (name != "sed" or any(x.startswith("-i") for x in texts)):
            targets = [x for x in texts[1:] if x.startswith(("/", "~", ".."))]
            if name in ("cp", "rsync", "ln", "install"):  # 从外面拿进来不算，看写到哪
                targets = [x for x in texts[-1:] if x in targets]
            if any(outside(x, folder) for x in targets):
                return True
    return False
