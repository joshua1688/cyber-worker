"""放大看（zoom）：画面上一小块看不清（小字、小图标、图片里的字），程序截下来放大，交给模型看图回答。
和电脑操作类助手通用的 zoom 一样，先看着截图定位（grounding）再放大：规划平时只读控件里的字、看不到截图，
所以没有编号可指时，先把整个窗口的截图给模型，让它框出要看的东西（窗口的千分比），再截那一块放大。
"""
from __future__ import annotations

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message

ANSWER_MAX = 400
WAIT = 60

RULES = ("这是电脑屏幕上一小块，放大后的样子。照实回答下面要看清的东西：写着什么字就照原样写，是什么图标、什么东西就说是什么。"
         "只说图里真有的，看不清、认不出就直接说看不清，不要猜。")


FIND = ("这是一个窗口的截图。找到下面说的东西在图上的位置，框住它（框大一点没关系，别切掉边）。"
        "坐标按图片宽高的千分比（0–1000），左上角是 0,0。只回一个 JSON 对象：{\"box\": [左, 上, 右, 下]}；"
        "图上没有就回 {\"box\": null}。")


def locate(llm: LLM, png: bytes, ask: str) -> tuple[float, float, float, float] | None:
    """在整个窗口的截图上框出要看的东西：(左, 上, 右, 下)，0–1 的比例；找不到、问不到给 None。"""
    try:
        raw = ask_json(llm, [Message("user", f"{FIND}\n\n要找的：{ask}", images=(png,))],
                       temperature=0.1, think=False, max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return None
    box = raw.get("box") if isinstance(raw, dict) else None
    if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box)):
        return None
    left, top, right, bottom = (min(1.0, max(0.0, float(v) / 1000)) for v in box)
    return (left, top, right, bottom) if right > left and bottom > top else None


FIND_ALL = ("这是屏幕上一块放大后的样子。把图上所有「{what}」都框出来（只露出一部分的也算），每个一个框。"
            "坐标按图片宽高的千分比（0–1000），左上角是 0,0。只回 JSON：{{\"boxes\": [[左, 上, 右, 下], …]}}；"
            "一个也没有就回 {{\"boxes\": []}}。")


def locate_all(llm: LLM, png: bytes, what: str, skip: list | None = None) -> list[tuple[float, float, float, float]]:
    """一次圈出图上所有符合的（选图验证、一格格的照片）：[(左, 上, 右, 下)]，0–1 的比例；问不到给空。
    先放大那一块再问比在整个窗口截图上问准得多（实测 16 宫格：整张图多一张少一张，放大后两次全对）。"""
    ask = FIND_ALL.format(what=what)
    if skip:  # 已经点过（选中）的：小小的勾模型常看不出来，直接告诉它在哪
        ask += ("\n这些位置已经点过、选上了（同样的千分比）：" + "、".join(
            "[" + ", ".join(str(round(v * 1000)) for v in b) + "]" for b in skip) + "。不要再框它们，只框别的。")
    try:
        raw = ask_json(llm, [Message("user", ask, images=(png,))],
                       temperature=0.1, think=False, max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return []
    out = []
    for box in (raw.get("boxes") if isinstance(raw, dict) else None) or []:
        if isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
            left, top, right, bottom = (min(1.0, max(0.0, float(v) / 1000)) for v in box)
            if right > left and bottom > top:
                out.append((left, top, right, bottom))
    return out


FIND_MANY = ("这是一个窗口的截图。分别框出下面每一样东西（每样一个框，框紧一点，正好框住它）。"
             "坐标按图片宽高的千分比（0–1000），左上角是 0,0。只回 JSON：{{{keys}}}；图上没有的写 null。\n{items}")


def locate_many(llm: LLM, png: bytes, names: list[str]) -> list[tuple[float, float, float, float] | None]:
    """一次框出几样东西（拖动时要知道拖哪个、对准哪里）：按 names 的顺序给 (左, 上, 右, 下) 0–1 比例，没有的 None。"""
    keys = [f"a{i}" for i in range(len(names))]
    ask = FIND_MANY.format(keys=", ".join(f'"{k}": [左, 上, 右, 下]' for k in keys),
                           items="\n".join(f"{k}：{n}" for k, n in zip(keys, names, strict=True)))
    try:
        raw = ask_json(llm, [Message("user", ask, images=(png,))], temperature=0.1, think=False, max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return [None] * len(names)
    out = []
    for k in keys:
        box = raw.get(k) if isinstance(raw, dict) else None
        if isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
            left, top, right, bottom = (min(1.0, max(0.0, float(v) / 1000)) for v in box)
            out.append((left, top, right, bottom) if right > left and bottom > top else None)
        else:
            out.append(None)
    return out


SOLVE = ("这是屏幕上一块放大后的样子，里面有一道要点图的题。题目原文：「{task}」（图上一般也印着题目）。\n"
         "先看懂题目要你做什么：题目里写的是字，就在图上找那几个字；画的是小图标，就找那几个图标；说的是一类东西"
         "（包含某样东西、不含某样东西），就找所有符合的。然后按要点的先后顺序，把每一处框出来"
         "（依次点击的按题目里的先后；没有先后的从左上到右下）。\n"
         "坐标按图片宽高的千分比（0–1000），左上角是 0,0。只回 JSON："
         "{{\"clicks\": [{{\"what\": \"这一处是什么\", \"box\": [左, 上, 右, 下]}}, …]}}；"
         "照题目什么都不用点就回 {{\"clicks\": []}}。")


def solve(llm: LLM, png: bytes, task: str, skip: list | None = None) -> list[tuple[str, tuple[float, float, float, float]]]:
    """看图做题：题目原文和那一块的图一起给模型，一次给出要点的每一处（按点的先后）：[(是什么, (左, 上, 右, 下))]，0–1 比例。
    不让规划先把题目转述成「要找什么」再一样样找：转述会读错（「依次点击：花 火 天」被当成找一朵花的图片）。"""
    ask = SOLVE.format(task=task)
    if skip:
        ask += ("\n这些位置已经点过、选上了（同样的千分比）：" + "、".join(
            "[" + ", ".join(str(round(v * 1000)) for v in b) + "]" for b in skip) + "。不要再框它们。")
    try:
        raw = ask_json(llm, [Message("user", ask, images=(png,))], temperature=0.1, think=False, max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return []
    out = []
    for one in (raw.get("clicks") if isinstance(raw, dict) else None) or []:
        box = one.get("box") if isinstance(one, dict) else None
        if isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
            left, top, right, bottom = (min(1.0, max(0.0, float(v) / 1000)) for v in box)
            if right > left and bottom > top:
                out.append((str(one.get("what") or "")[:20], (left, top, right, bottom)))
    return out


PICK_CELLS = ("这是屏幕上一块放大后的样子：一格一格的图，每格左上角标了编号（1–{n}，按行从左到右）。题目：「{what}」。\n"
              "一格一格判断：哪些格子里有题目要的东西，哪怕只露出一小部分（一个轮子、一角、被格子边切到的一截）也算；"
              "一张大图切成的格子，东西跨了几格，每一格都算。{only}{skip}"
              "只回 JSON：{{\"cells\": [编号, …]}}，一格都没有就回 {{\"cells\": []}}。")


def pick_cells(llm: LLM, png: bytes, what: str, n: int, only: list[int] | None = None,
               skip: list[int] | None = None) -> list[int] | None:
    """格子题按格子判断：图上每格标了编号，回含有题目要的东西（哪怕一部分）的格子编号，从小到大。问不到是 None。
    only：只看这几格（换了新图的那几格）；skip：已经选上的，不再列。"""
    ask = PICK_CELLS.format(
        n=n, what=what,
        only=f"这次只看第 {'、'.join(map(str, only))} 格（别的格子不用管）。" if only else "",
        skip=f"第 {'、'.join(map(str, skip))} 格已经选上了，不要再列。" if skip else "")
    try:
        raw = ask_json(llm, [Message("user", ask, images=(png,))], temperature=0.1, think=False, max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return None
    cells = raw.get("cells") if isinstance(raw, dict) else None
    if not isinstance(cells, list):
        return None
    allowed = set(only) if only else set(range(1, n + 1))
    return sorted({int(c) for c in cells if isinstance(c, int | float) and int(c) in allowed} - set(skip or ()))


SAME_CELL = ("两张图是屏幕上同一个格子：第一张是点之前，第二张是点之后。点之后是同一张图被选上了（缩小一圈、打勾、"
             "加了边框或颜色变了），还是换成了另一张不一样的图？只回 JSON：{\"answer\": \"选上\"} 或 {\"answer\": \"换了\"}；"
             "看不出来回 {\"answer\": null}。")


def same_cell(llm: LLM, before: bytes, after: bytes) -> bool | None:
    """程序拿不准时问模型：点之后这一格还是那张图（选上了）True，换了新图 False，看不出来 None。"""
    try:
        raw = ask_json(llm, [Message("user", SAME_CELL, images=(before, after))], temperature=0.1, think=False,
                       max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return None
    answer = raw.get("answer") if isinstance(raw, dict) else None
    return True if answer == "选上" else False if answer == "换了" else None


def look(llm: LLM, png: bytes, ask: str) -> str:
    """回答放大后的这一块里「ask」问的；问不到给空。"""
    try:
        text = llm.chat([Message("user", f"{RULES}\n\n要看清的：{ask}", images=(png,))],
                        temperature=0.1, think=False, max_seconds=WAIT)
    except (LLMError, LLMTooLong, LLMUnavailable):
        return ""
    return " ".join(str(text or "").split())[:ANSWER_MAX]
