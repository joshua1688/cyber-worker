"""show（积木 / 拼图 / 列表 / 表格 / 大图给用户看）和 screenshot（截一块给用户）的硬规矩。"""

from __future__ import annotations

import json
import re

from cyber_worker.engine.chat import safe_suggest
from cyber_worker.engine.planner import blocks
from cyber_worker.engine.planner.checks import LISTED, PLACEHOLDER, SHOW_NAMES, SHOWN, UNDERWAY, form
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import SHOW_KINDS
from cyber_worker.engine.planner.tools.control import files_form
from cyber_worker.engine.planner.tools.web import listed_again

CAPTURE_ID = re.compile(r"截图编号 (\d{4}-\d{2}-\d{2}/[0-9a-f]{16}\.\w+)")  # 截图工具交回的编号


@form("show")
def _show_form(tool: str, args: dict, s: Situation) -> dict:
    if args.get("suggest"):  # 建议只是顺带的：不合适就不带，不为它退回重问
        args = {**args, "suggest": safe_suggest(args["suggest"])}
    if "files" in args:
        args = {**args, "files": files_form(args["files"])}
    if args.get("links") and not any(x.startswith(LISTED) for x in s.done):
        again = listed_again(s)
        if again:  # 用户这次又发来这个网址：网页可能变了，旧清单不算数
            raise Rejected(f"用户这次又发来了 {again}，要的是现在的样子：先 web_list 重新抓，再用 show 列出来；"
                           "只有「下第 3 个」这类接着刚才清单的话才直接用记住的清单")
    kind = str(args.get("kind") or "")
    if kind == "blocks":
        try:
            args = {**args, "blocks": blocks.check(args.get("blocks"))}
        except blocks.BlockError as e:
            raise Rejected(f"show 的积木不对：{e}") from None
    need = {"blocks": "blocks", "grid": "groups", "list": "rows", "table": "cells", "image": "shots"}.get(kind)
    if need is None:
        raise Rejected(f"show 的 kind 只能是 {'/'.join(SHOW_KINDS)}")
    filled = kind == "list" and (args.get("videos") or args.get("links"))  # 内容由程序填
    if not filled and (not isinstance(args.get(need), list) or not args.get(need)):
        raise Rejected(f"show kind={kind} 要写 {need}")
    if kind == "image" and len(args["shots"]) > 2:
        raise Rejected("show kind=image 最多两张（一张看清楚，两张对比）；更多的用 grid")
    taken = [m.group(1) for x in s.done for m in [CAPTURE_ID.search(x)] if m]
    if taken and '"type": "read"' not in json.dumps(args, ensure_ascii=False) \
            and not any(t in json.dumps(args, ensure_ascii=False) for t in taken):  # read 积木放读到的：配图程序填
        raise Rejected("这次截好的图一张都没放进卡片：用 kind=blocks，图写 {\"capture\": 截图编号}（"
                       + "、".join(taken[-6:]) + "）")
    answer = str(args.get("answer") or "").strip()
    if answer and (UNDERWAY.search(answer) or PLACEHOLDER.fullmatch(answer)):
        raise Rejected("show 的 answer 是这件事的最后回答：写做成了什么、结果是什么；还没做完就先不写 answer")
    if any(x.startswith(f"{SHOWN}{SHOW_NAMES[kind]}") for x in s.done):  # 本地模型会一遍遍重复给同一种：拦下
        raise Rejected(f"这件事里已经用{SHOW_NAMES[kind]}给用户看过了，不要再给一遍：用 finish 回答用户")
    return args


@form("screenshot")
def _screenshot_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("target") or "").strip() and not str(args.get("look") or "").strip():
        raise Rejected("screenshot 要写 target（那一项的编号）或 look（要截的是什么样的东西）")
    return args


@form("see_image")
def _see_image_form(tool: str, args: dict, s: Situation) -> dict:
    m = CAPTURE_ID.search(f"截图编号 {str(args.get('capture') or '').strip().removeprefix('截图编号').strip()}")
    if m is None:
        raise Rejected("see_image 的 capture 要写截图编号（像 2026-12-11/0123456789abcdef.jpg），照「附图：截图编号 …」抄")
    return {**args, "capture": m.group(1)}


@form("listen")
def _listen_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("target") or "").strip() and not str(args.get("look") or "").strip():
        raise Rejected("listen 要写 target（那条语音的编号）或 look（是画面上哪一条语音）")
    return args
