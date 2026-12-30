"""show（积木 / 拼图 / 列表 / 表格 / 大图给用户看）和 screenshot（截一块给用户）的硬规矩。"""

from __future__ import annotations

import json
import re

from cyber_worker.engine.planner import blocks
from cyber_worker.engine.planner.checks import (
    ASKED,
    LISTED,
    PLACEHOLDER,
    SHOW_NAMES,
    SHOWN,
    UNDERWAY,
    about_to,
    claims_recorded,
    form,
    promised_only,
    rule,
    squeeze,
)
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import CHAT_STYLES, SHOW_KINDS
from cyber_worker.engine.planner.tools.control import files_form
from cyber_worker.engine.planner.tools.screen import check_borrow_allowed, program_names
from cyber_worker.engine.planner.tools.web import listed_again

CAPTURE_ID = re.compile(r"截图编号 (\d{4}-\d{2}-\d{2}/[0-9a-f]{16}\.\w+)")  # 截图工具交回的编号


@form("show")
def _show_form(tool: str, args: dict, s: Situation) -> dict:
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
    # 还没记就说记好了、说「下面讲」却没讲、说「现在就剪」却没剪：卡片照样给（重写一遍很慢），回答先不收，做完写全再交差
    left = about_to(answer, " ".join([s.task, *s.steers])) if answer else ""
    if answer and (claims_recorded(answer, s) or promised_only(answer) or left):
        args = {**{k: v for k, v in args.items() if k != "answer"}, **({"to_do": left} if left else {})}
    if any(x.startswith(f"{SHOWN}{SHOW_NAMES[kind]}") for x in s.done):  # 本地模型会一遍遍重复给同一种：拦下
        raise Rejected(f"这件事里已经用{SHOW_NAMES[kind]}给用户看过了，不要再给一遍：用 finish 回答用户")
    return args


@form("screenshot")
def _screenshot_form(tool: str, args: dict, s: Situation) -> dict:
    if args.get("start") or args.get("end") or args.get("whole"):
        args = {**args, "long": True}
    if not str(args.get("target") or "").strip() and not str(args.get("look") or "").strip() and not args.get("long"):
        raise Rejected("screenshot 要写 target（那一项的编号）、look（要截的是什么样的东西），或者 long: true（滚着截成长图）")
    return args


# 用户自己说要截屏幕、截图，才截他的桌面：全屏会带上他开着的别的窗口
SAID_SHOOT = re.compile(r"截|快照|screenshot", re.I)
SAID_SCREEN = re.compile(r"全屏|整个?屏|屏幕|桌面|截屏|full ?screen", re.I)


@form("capture_desktop")
def _capture_desktop_form(tool: str, args: dict, s: Situation) -> dict:
    if args.get("area") not in ("screen", "window"):
        raise Rejected("capture_desktop 要写 area：screen（一整块屏）或 window（一个窗口）")
    for key, most in (("delay", 60), ("display", 16)):
        try:
            ok = 0 <= float(args.get(key) or 0) <= most
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise Rejected(f"capture_desktop 的 {key} 要写 0 到 {most} 的数字")
    return args


@rule("capture_desktop")
def _capture_desktop_rule(tool: str, args: dict, s: Situation) -> dict:
    """用户的桌面上什么都有：他说了要截、说了截哪个，或者问过他，才截。"""
    said = " ".join((s.task, *s.steers))
    asked = any(ASKED.match(x) for x in s.done)
    program, window = str(args.get("program") or "").strip(), str(args.get("window") or "")
    if args["area"] == "screen":
        if asked or (SAID_SHOOT.search(said) and SAID_SCREEN.search(said)):
            return args
        raise Rejected("全屏会带上用户开着的别的窗口：他没说要截全屏、屏幕、桌面，就先 ask_user 问截全屏还是截哪个窗口")
    if not program:
        if asked or SAID_SHOOT.search(said):
            return args
        raise Rejected("用户没说要截图：先 ask_user 问要不要截、截哪个窗口")
    if any(n in {x.casefold() for x in s.glance_ok} for n in program_names(program, window, s)):
        return args
    try:
        check_borrow_allowed(program, s, window)
    except Rejected:
        raise Rejected(f"用户没说过要截「{program}」：先 ask_user 问截哪个窗口（选项写开着的程序名，加一个「不用了」）") from None
    return args


IMAGES_MAX = 9  # see_image 一次最多一起看几张


@form("see_image")
def _see_image_form(tool: str, args: dict, s: Situation) -> dict:
    given = args.get("captures")
    given = [args.get("capture"), *(given if isinstance(given, list) else [given])]
    found = [CAPTURE_ID.search(f"截图编号 {str(x).strip().removeprefix('截图编号').strip()}") for x in given if x]
    if not found or None in found:
        raise Rejected("see_image 的 captures 要写截图编号（像 2026-12-11/0123456789abcdef.jpg），照「附图：截图编号 …」抄")
    rels = list(dict.fromkeys(m.group(1) for m in found if m))
    if len(rels) > IMAGES_MAX:
        raise Rejected(f"see_image 一次最多看 {IMAGES_MAX} 张，分几次看")
    return {"captures": rels, "ask": str(args.get("ask") or "")}


SCENE_MAX = 200   # 演角色的开场最多几个字
CHAT_ROUNDS = 30  # 没说聊多久时，一次最多替用户连着发这么多句
CHAT_MINUTES = 120  # 一次最多聊多久


@form("chat_along")
def _chat_along_form(tool: str, args: dict, s: Situation) -> dict:
    how, said = str(args.get("how") or "").strip(), squeeze(str(args.get("said") or ""))
    if not how:
        raise Rejected("chat_along 要写 how：用户交代的怎么聊、什么时候停")
    if len(said) < 4 or not any(said in squeeze(t) for t in (s.task, *s.steers, *s.new_words)):
        raise Rejected("chat_along 写的话会直接发出去：said 要照抄用户让你直接聊的那句原话。"
                       "他没这么说过，就先 ask_user，或者写好用 to_review")
    try:
        rounds, minutes = int(args.get("rounds") or 0), float(args.get("minutes") or 0)
    except (TypeError, ValueError):
        raise Rejected("chat_along 的 rounds、minutes 要写数字") from None
    if minutes > CHAT_MINUTES:
        raise Rejected(f"chat_along 一次最多聊 {CHAT_MINUTES} 分钟：跟用户说清楚，照这个时间聊")
    if args.get("style") and args["style"] not in CHAT_STYLES:
        args = {k: v for k, v in args.items() if k != "style"}
    scene = " ".join(str(args.get("scene") or "").split())
    if len(scene) > SCENE_MAX:
        raise Rejected(f"chat_along 的 scene 太长：{SCENE_MAX} 字以内，讲清谁演谁、什么场面就行")
    args = {k: v for k, v in args.items() if k != "scene"} | ({"scene": scene} if scene else {})
    limit = CHAT_ROUNDS if not minutes else rounds  # 有时间管着，句数不另外封顶
    return {**args, "how": how, **({"rounds": max(1, min(rounds, limit))} if rounds > 0 else {}),
            **({"minutes": minutes} if minutes > 0 else {})}


@form("listen")
def _listen_form(tool: str, args: dict, s: Situation) -> dict:
    if not str(args.get("target") or "").strip() and not str(args.get("look") or "").strip():
        raise Rejected("listen 要写 target（那条语音的编号）或 look（是画面上哪一条语音）")
    return args
