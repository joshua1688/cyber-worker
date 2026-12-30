"""任务卡上的「在终端里打开」：开一个真的终端窗口，用原版程序接着这次会话，用户自己跟它说。

优先用用户自己装的那个程序，没装就用派活时带的那份。没有接着聊的写法的智能体不给这个按钮。
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from cyber_worker.infra.mcp.link import search_path

RESUME = {"claude": ("claude", "--resume"), "codex": ("codex", "resume")}  # 哪家：程序名、接着一次会话的写法
_ID = re.compile(r"[A-Za-z0-9][\w-]{7,127}")


def program_of(key: str, home: Path) -> str:
    """接着聊用哪个程序；没有是空的。home：派活时装在哪。"""
    if key not in RESUME:
        return ""
    name = RESUME[key][0]
    if found := shutil.which(name, path=search_path(())):
        return found
    file = f"{name}.exe" if sys.platform == "win32" else name
    return next((str(p) for p in sorted(home.rglob(file)) if p.is_file() and p.parent.name != ".bin"), "")


def command_of(key: str, session: str, home: Path) -> list[str] | None:
    """在终端里敲的那条命令；接不上（不认识的智能体、没有程序、会话编号不对）是 None。"""
    program = program_of(key, home) if _ID.fullmatch(session) else ""
    return [program, RESUME[key][1], session] if program else None


def open_in(folder: Path, cmd: list[str], script: Path) -> None:
    """在 folder 里开一个终端窗口跑 cmd。"""
    if sys.platform == "win32":
        subprocess.Popen(cmd, cwd=folder, creationflags=subprocess.CREATE_NEW_CONSOLE)  # type: ignore[attr-defined]
        return
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(f"#!/bin/zsh -l\ncd {shlex.quote(str(folder))} || exit 1\nclear\n{shlex.join(cmd)}\n", encoding="utf-8")
    script.chmod(0o700)
    subprocess.run(["open", str(script)], check=True, timeout=20)
