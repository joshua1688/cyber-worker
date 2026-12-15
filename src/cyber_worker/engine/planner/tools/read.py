"""读画面的工具（find / extract / wait_for）：参数写法的硬规矩。"""

from __future__ import annotations

import re

from cyber_worker.engine.planner.checks import form
from cyber_worker.engine.planner.situation import Rejected, Situation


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


@form("list_files", "read_file")
def _local_file_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("path") or "").strip():
        raise Rejected(f"{tool} 要写 path：完整路径（工具结果、清单里写着的照抄）")
    return args
