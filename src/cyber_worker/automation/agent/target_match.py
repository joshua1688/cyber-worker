"""模型决定时看到的控件，动手时还是不是它：编号换了、名字变了、灰的亮了，各怎么算。"""
from __future__ import annotations

import re

from cyber_worker.automation.agent.labels import STATES
from cyber_worker.automation.agent.wait_settle import opened
from cyber_worker.engine.planner.checks import PAY_WORD


def unmark(text: str) -> str:
    return re.sub(STATES, "", text)


def _same_thing(label: str) -> str:
    """比较是不是同一个东西：框里的字、勾选状态本来就会变。"""
    return "输入框" if label.startswith("输入框") else unmark(label)


def target_moved(args: dict, planned: dict, now: dict) -> str:
    """模型决定时看到的控件现在还是不是它。列表滚动、重新排序后，同一个位置可能已经是别的东西（点错人比不点更糟）。"""
    for key in ("target", "to"):
        ref = str(args.get(key) or "")
        if ref not in planned:  # 按字写的目标，到时候按字找
            continue
        was, is_now = planned[ref], now.get(ref)
        if (is_now is None or _same_thing(was) != _same_thing(is_now)) and not opened(was, is_now, PAY_WORD.search):
            shown = f"现在是「{is_now}」" if is_now is not None else "已经不在画面上了"
            return f"操作 {ref}（{was}）失败：界面变了，它{shown}。看当前画面重新决定"
    return ""


def relocated(args: dict, planned: dict, now: dict) -> tuple[dict, dict]:
    """有的程序每动一下就把控件整个重画，编号全换了，可东西还在原处（棋盘的格子、手里的牌）。
    原来的编号不在了、画面上又只有一个和它同名的，就是它：换成新编号接着做，不算界面变了。
    同名的有好几个就分不清是哪一个，照旧不做。返回（改过的参数, 改过的画面记录）。"""
    for key in ("target", "to"):
        ref = str(args.get(key) or "")
        if ref not in planned or ref in now or not _same_thing(planned[ref]).strip():
            continue
        same = [r for r, label in now.items() if _same_thing(label) == _same_thing(planned[ref])]
        if len(same) == 1:
            args, planned = {**args, key: same[0]}, {**planned, same[0]: now[same[0]]}
    return args, planned
