"""网络记录工具（net_list / net_get / net_save / net_more / click_capture）的规矩：
编号要是 net_list 给过的那种，类型、范围只认认识的。"""

from __future__ import annotations

import re

from cyber_worker.engine.planner.checks import rule
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools.screen import on_screen

KINDS = {"document", "api", "image", "media", "script", "style", "font", "ws", "other"}
CONTENTS = {"comment", "post", "video", "product", "user", "message", "article"}
SCOPES = {"url", "req_headers", "req_body", "resp_headers", "resp_body"}
PAGES_MAX, LIMIT_MAX, WAIT_MAX = 20, 1000, 15
ID = re.compile(r"^[0-9a-f]{16}$")


@rule("net_list")
def _net_list(tool: str, args: dict, s: Situation) -> dict:
    for key, known in (("kinds", KINDS), ("contents", CONTENTS), ("scopes", SCOPES)):
        got = args.get(key)
        if isinstance(got, str):
            got = [got]
        if got:
            bad = [x for x in got if x not in known]
            if bad:
                raise Rejected(f"{key} 里的 {'、'.join(map(str, bad))} 不认识：只能写 {' / '.join(sorted(known))}")
            args[key] = list(got)
    return args


@rule("net_get")
@rule("net_save")
@rule("net_more")
def _net_one(tool: str, args: dict, s: Situation) -> dict:
    ex_id = str(args.get("id") or "").strip()
    if not ID.match(ex_id):
        raise Rejected(f"{tool} 的 id 要写 net_list 列出来的编号（16 位，如 3f9a0c1b2d4e5f60），先用 net_list 找")
    if tool == "net_more":
        for key, low, high, default in (("pages", 1, PAGES_MAX, 5), ("limit", 1, LIMIT_MAX, 100)):
            try:
                args[key] = max(low, min(high, int(args.get(key) or default)))
            except (TypeError, ValueError):
                raise Rejected(f"net_more 的 {key} 要写数字") from None
    return {**args, "id": ex_id}


@rule("click_capture")
def _click_capture(tool: str, args: dict, s: Situation) -> dict:
    """点的这一下和 click 一样核对（发送、付款、点错对象的规矩都照旧），只多一个等几秒。"""
    try:
        wait = max(1.0, min(WAIT_MAX, float(args.get("wait") or 4)))
    except (TypeError, ValueError):
        raise Rejected("click_capture 的 wait 要写秒数") from None
    return {**on_screen("click", {"target": args.get("target")}, s), "wait": wait}
