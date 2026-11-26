"""show（拼图 / 列表 / 表格 / 大图给用户看）的硬规矩。"""

from __future__ import annotations

from cyber_worker.engine.chat import safe_suggest
from cyber_worker.engine.planner.checks import _PLACEHOLDER, _UNDERWAY, LISTED, SHOW_NAMES, SHOWN, form
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import SHOW_KINDS
from cyber_worker.engine.planner.tools.web import _listed_again


@form("show")
def _show_form(tool: str, args: dict, s: Situation) -> dict:
    if args.get("suggest"):  # 建议只是顺带的：不合适就不带，不为它退回重问
        args = {**args, "suggest": safe_suggest(args["suggest"])}
    if args.get("links") and not any(x.startswith(LISTED) for x in s.done):
        again = _listed_again(s)
        if again:  # 用户这次又发来这个网址：网页可能变了，旧清单不算数
            raise Rejected(f"用户这次又发来了 {again}，要的是现在的样子：先 web_list 重新抓，再用 show 列出来；"
                           "只有「下第 3 个」这类接着刚才清单的话才直接用记住的清单")
    kind = str(args.get("kind") or "")
    need = {"grid": "groups", "list": "rows", "table": "cells", "image": "shots"}.get(kind)
    if need is None:
        raise Rejected(f"show 的 kind 只能是 {'/'.join(SHOW_KINDS)}")
    filled = kind == "list" and (args.get("videos") or args.get("links"))  # 内容由程序填
    if not filled and (not isinstance(args.get(need), list) or not args.get(need)):
        raise Rejected(f"show kind={kind} 要写 {need}")
    if kind == "image" and len(args["shots"]) > 2:
        raise Rejected("show kind=image 最多两张（一张看清楚，两张对比）；更多的用 grid")
    answer = str(args.get("answer") or "").strip()
    if answer and (_UNDERWAY.search(answer) or _PLACEHOLDER.fullmatch(answer)):
        raise Rejected("show 的 answer 是这件事的最后回答：写做成了什么、结果是什么；还没做完就先不写 answer")
    if any(x.startswith(f"{SHOWN}{SHOW_NAMES[kind]}") for x in s.done):  # 本地模型会一遍遍重复给同一种：拦下
        raise Rejected(f"这件事里已经用{SHOW_NAMES[kind]}给用户看过了，不要再给一遍：用 finish 回答用户")
    return args
