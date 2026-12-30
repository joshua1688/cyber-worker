"""派活给别的智能体（run_agent）的硬规矩：有这个智能体；在一个说得清的文件夹里干。"""

from __future__ import annotations

from pathlib import Path

from cyber_worker.engine.planner.checks import rule
from cyber_worker.engine.planner.situation import Rejected, Situation

IMAGES_MAX = 5


@rule("run_agent")
def _run_agent(tool: str, args: dict, s: Situation) -> dict:
    if not s.agents:
        raise Rejected("还没有能派活的智能体：请用户去 设置 › 智能体 安装")
    named = str(args.get("agent") or "").strip().casefold()
    who = next((a for a in s.agents if named in (a.key.casefold(), a.title.casefold())), None) if named else None
    if named and who is None:
        raise Rejected(f"没有能用的「{args.get('agent')}」，现在能派活的：{'、'.join(a.title for a in s.agents)}。"
                       "用户点名要它，就告诉用户去 设置 › 智能体 安装或登录")
    out: dict = {"agent": who.key if who else "", "task": str(args.get("task") or "").strip(),
                 "fresh": args.get("fresh") is True, "stop": args.get("stop") is True, "folder": ""}
    listed = args.get("images")
    if pictures := [x for v in (listed if isinstance(listed, list) else []) if (x := str(v).strip())]:
        out["images"] = pictures[:IMAGES_MAX]
    if given := str(args.get("folder") or "").strip():
        out["folder"] = str(folder_of(given))
    return out


def folder_of(given: str) -> Path:
    path = Path(given).expanduser()
    if not path.is_absolute():
        raise Rejected("folder 要写完整路径；不知道在哪，先用 list_files 找，找不到就问用户")
    path = path.resolve()
    if path == Path(path.anchor) or path == Path.home() or path in Path.home().parents:
        raise Rejected("这个范围太大了，它会动到不相干的东西：写具体是哪个项目的文件夹，不知道就问用户")
    if path.exists() and not path.is_dir():
        raise Rejected("folder 是一个文件：写它所在的文件夹")
    if not path.exists() and not path.parent.is_dir():
        raise Rejected(f"没有「{path}」这个文件夹：先用 list_files 找对，找不到就问用户")
    return path
