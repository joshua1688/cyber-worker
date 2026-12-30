"""放大看（zoom）：画面上一小块看不清（小字、小图标、图片里的字），程序截下来放大，交给模型看图回答。
规划平时只读控件里的字、看不到截图。没有编号可指时先看整张（look_whole）：整张就看得清的一次答完
（实测 IQ 测试 17 题里 14 题和放大后的答案一样，每题 47 秒 → 11 秒）；看不清时同一问里框出要放大的那块，
再截那一块放大（look）。
"""
from __future__ import annotations

from collections.abc import Sequence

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
    return box_of(raw.get("box") if isinstance(raw, dict) else None)


def box_of(box) -> tuple[float, float, float, float] | None:
    """模型回的 [左, 上, 右, 下]（0–1000）→ 0–1 的比例；不像个框就是 None。"""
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
              "先一格一格看：每一格里看得到题目要的东西的哪一部分（整个、一角、一截、边上露出一点），没有就写「没有」；"
              "格子边上被切到的一小截也要写出来，一张大图切成的格子，东西跨了几格，每一格都要写到。"
              "再按这个挑出格子：露出一点也算，写了「没有」的不选。{only}{skip}\n"
              "只回 JSON：{{\"each\": {{\"1\": \"…\", …, \"{n}\": \"…\"}}, \"cells\": [编号, …]}}，一格都没有 cells 就是 []。")


PICK_TRIES = 2


def pick_cells(llm: LLM, png: bytes, what: str, n: int, only: list[int] | None = None,
               skip: list[int] | None = None) -> list[int] | None:
    """格子题按格子判断：图上每格标了编号，回含有题目要的东西（哪怕一部分）的格子编号，从小到大。问不到是 None。
    only：只看这几格（换了新图的那几格）；skip：已经选上的，不再列。"""
    ask = PICK_CELLS.format(
        n=n, what=what,
        only=f"这次只看第 {'、'.join(map(str, only))} 格（别的格子不用管）。" if only else "",
        skip=f"第 {'、'.join(map(str, skip))} 格已经选上了，不要再列。" if skip else "")
    cells = None
    for _ in range(PICK_TRIES):  # 问不到就再问一次：问不到时调用方只能按东西圈，圈出的位置不一定落在对的格子里
        try:
            raw = ask_json(llm, [Message("user", ask, images=(png,))], temperature=0.1, think=False, max_seconds=WAIT)
        except LLMUnavailable:
            return None
        except LLMTooLong:
            continue
        cells = raw.get("cells") if isinstance(raw, dict) else None
        if isinstance(cells, list):
            break
    if not isinstance(cells, list):
        return None
    allowed = set(only) if only else set(range(1, n + 1))
    return sorted({int(c) for c in cells if isinstance(c, int | float) and int(c) in allowed} - set(skip or ()))


PICK_MAIN = ("这是屏幕上一块放大后的样子：一格一格的图，每格左上角标了编号（1–{n}，按行从左到右）。要找的是「{what}」。\n"
             "一格一格看，每格写一个：「主角」= 这格的图主要画的就是它（一眼看到的那个东西）；"
             "「背景」= 它只在背景里、角落里露出一点，这格主要画的是别的；「没有」= 看不到它。{skip}\n"
             "只回 JSON：{{\"each\": {{\"1\": \"主角|背景|没有\", …, \"{n}\": \"…\"}}}}")


def pick_main(llm: LLM, png: bytes, what: str, n: int, skip: list[int] | None = None) -> tuple[list[int], list[int]] | None:
    """按一样东西挑格子（不是整道题）：只挑它是主角的格子；它只在背景里露一点的另列出来，不选。
    回（主角的格子, 只在背景里有的格子），从小到大；问不到是 None。skip：已经选上的，不再列。"""
    ask = PICK_MAIN.format(n=n, what=what, skip=f"第 {'、'.join(map(str, skip))} 格已经选上了，不用写。" if skip else "")
    each = None
    for _ in range(PICK_TRIES):
        try:
            raw = ask_json(llm, [Message("user", ask, images=(png,))], temperature=0.1, think=False, max_seconds=WAIT)
        except LLMUnavailable:
            return None
        except LLMTooLong:
            continue
        each = raw.get("each") if isinstance(raw, dict) else None
        if isinstance(each, dict):
            break
    if not isinstance(each, dict):
        return None
    done = set(skip or ())
    kind = {int(k): str(v) for k, v in each.items() if str(k).isdigit() and 1 <= int(k) <= n and int(k) not in done}
    return (sorted(c for c, v in kind.items() if "主角" in v), sorted(c for c, v in kind.items() if "背景" in v))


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


IS_IT = ("这是屏幕上裁下来的一小块，红框里是准备点的东西。先认清红框里到底是什么（图标就说形状，有字就照写），"
         "再判断它是不是要找的「{what}」。要找的里说的位置（左边、第几个）不用管，只看东西对不对。"
         "形状相近但意思不同的图标（爱心和气泡、星星和爱心）算不是。"
         "只回 JSON：{{\"shown\": \"红框里是什么，15 个字以内\", \"same\": true 或 false}}；看不清、拿不准 same 写 null。")


def is_it(llm: LLM, png: bytes, what: str) -> tuple[bool | None, str]:
    """点之前核对选中的那一处：(是不是要找的, 看到的是什么)；拿不准、问不到是 None。"""
    try:
        raw = ask_json(llm, [Message("user", IS_IT.format(what=what), images=(png,))], temperature=0.1, think=False,
                       max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return None, ""
    if not isinstance(raw, dict):
        return None, ""
    same = raw.get("same")
    return (same if isinstance(same, bool) else None), str(raw.get("shown") or "").strip()[:30]


SAME_FILES = ("前 {n} 张图是要交出去的文件，按顺序是：{kinds}（视频给的是开头的画面）。最后一张是现在的屏幕，"
              "上面有准备交出去的附件：缩略图、预览或整张打开的图。核对屏幕上的附件是不是这几个文件。"
              "缩略图会裁掉边、变小，画面内容对得上就算是；封面和开头不是同一刻，但场景一样也算是。"
              "内容明显是另一样东西，或者要的是视频、放的却是一张图片，算不是。"
              "屏幕上看不到附件、还在加载、拿不准，same 写 null。"
              "只回 JSON：{{\"shown\": \"屏幕上的附件是什么，20 个字以内\", \"same\": true、false 或 null}}")


def same_files(llm: LLM, files: Sequence[tuple[str, bytes]], screen: bytes) -> tuple[bool | None, str]:
    """交出去之前核对：（屏幕上的附件是不是这几个文件, 屏幕上的是什么）；拿不准、问不到是 None。"""
    ask = SAME_FILES.format(n=len(files), kinds="、".join(kind for kind, _ in files))
    try:
        raw = ask_json(llm, [Message("user", ask, images=(*(pic for _, pic in files), screen))], temperature=0.1,
                       think=False, max_seconds=WAIT)
    except (LLMError, LLMTooLong, LLMUnavailable):
        return None, ""
    same = raw.get("same") if isinstance(raw, dict) else None
    return (same if isinstance(same, bool) else None), str((raw or {}).get("shown") or "").strip()[:40]


def look(llm: LLM, png: bytes, ask: str) -> str:
    """回答放大后的这一块里「ask」问的；问不到给空。"""
    try:
        text = llm.chat([Message("user", f"{RULES}\n\n要看清的：{ask}", images=(png,))],
                        temperature=0.1, think=False, max_seconds=WAIT)
    except (LLMError, LLMTooLong, LLMUnavailable):
        return ""
    return " ".join(str(text or "").split())[:ANSWER_MAX]


WHOLE = ("这是一个窗口的整张截图。回答下面要看清、要回答的：{ask}\n"
         "图上看得清就直接回答：写着什么字照原样写，是什么东西就说是什么，问的是一道题就做出来、给答案和一句理由；只说图里真有的。"
         "要看的东西在图上太小、看不清，就不要猜，框出要放大的那一块"
         "（框大一点、别切掉边，坐标按图片宽高的千分比 0–1000，左上角是 0,0）。"
         "只回一个 JSON 对象：看清了 {{\"answer\": \"…\", \"area\": [左, 上, 右, 下]}}（area 框住你回答依据的那一块，"
         "比如整道题）；要放大 {{\"zoom\": [左, 上, 右, 下]}}。")
WHOLE_MAX = 800


def look_whole(llm: LLM, png: bytes, ask: str) -> tuple[str, tuple[float, float, float, float] | None]:
    """先看整张：看得清就直接回答（一次就够），框是回答依据的那一块（换题时比它变没变）；
    看不清就回要放大的那一块（窗口的 0–1 比例），省掉另外找位置那一问。问不到是 ("", None)。"""
    try:
        raw = ask_json(llm, [Message("user", WHOLE.format(ask=ask), images=(png,))],
                       temperature=0.1, think=True, max_seconds=WAIT * 2)
    except (LLMTooLong, LLMUnavailable):
        return "", None
    if not isinstance(raw, dict):
        return "", None
    answer = " ".join(str(raw.get("answer") or "").split())[:WHOLE_MAX]
    if answer:
        return answer, box_of(raw.get("area"))
    return "", box_of(raw.get("zoom"))


PICK_FRAME = ("图上是同一块画面在 {n} 个不同状态下的样子（拖滑块时一路截下来的），每格左上角有编号 1–{n}。"
              "要的是：{want}。仔细比较每一格，哪一格最符合？"
              "要判断正没正、歪没歪时，所有线索都用上：字（含字幕、招牌）能正着读、地平线和水面是平的、楼和树和电线杆是竖的、"
              "人和动物是站着的、天在上地在下；每格画了淡淡的水平、竖直参考线，可以拿来比。"
              "{skip}只回 JSON：{{\"pick\": 编号}}；没有一格符合回 {{\"pick\": null}}。")


def pick_frame(llm: LLM, png: bytes, want: str, n: int, skip: list[int] | None = None) -> int | None:
    """一路截下来的几种状态拼成一张（每格标了编号），挑最符合 want 的那一格（1 开始）。问不到、都不符合是 None。
    skip：已经看过不对的那几格，不再挑。"""
    note = f"第 {'、'.join(map(str, skip))} 格已经仔细看过，不对，不要再挑。" if skip else ""
    try:
        # 直接回答：实测和先想再答一样准（12 题里差 ≤10° 都是 8 题），每问从几十秒降到两三秒；挑反的靠松手前那次确认拦
        raw = ask_json(llm, [Message("user", PICK_FRAME.format(n=n, want=want, skip=note), images=(png,))],
                       temperature=0.1, think=False, max_seconds=WAIT * 2)
    except (LLMTooLong, LLMUnavailable):
        return None
    pick = raw.get("pick") if isinstance(raw, dict) else None
    if not isinstance(pick, int | float) or not 1 <= int(pick) <= n or int(pick) in (skip or []):
        return None
    return int(pick)


CHECK_FRAME = ("这是拖滑块调好以后的样子（放大了，画了淡淡的水平、竖直参考线）。要的是：{want}。现在符合吗？"
               "要判断正没正时，所有线索都用上：字（含字幕、招牌）能正着读、地平线是平的、楼和树是竖的、人是站着的、天在上地在下；"
               "倒过来（转了半圈）、侧过来都不算。"
               "只回 JSON：{{\"ok\": true}} 或 {{\"ok\": false}}；看不出来回 {{\"ok\": null}}。")


def check_frame(llm: LLM, png: bytes, want: str) -> bool | None:
    """松手前再看一眼：调好的这一张符不符合 want。看不出来、问不到是 None。"""
    try:
        raw = ask_json(llm, [Message("user", CHECK_FRAME.format(want=want), images=(png,))],
                       temperature=0.1, think=True, max_seconds=WAIT * 2)
    except (LLMTooLong, LLMUnavailable):
        return None
    ok = raw.get("ok") if isinstance(raw, dict) else None
    return ok if isinstance(ok, bool) else None


RANK_MARKED = ("这是一个窗口的截图，上面用彩色框和号码标出了 {n} 个候选，都像「{what}」。要找的是：{want}。\n"
               "给每个号码打一个 0–1 的把握：它就是要找的那个的可能有多大。题目、说明文字里画的示意小图只是提示，"
               "不是能操作的东西，给低分。只回 JSON：{{\"scores\": {{\"1\": 0.9, \"2\": 0.1}}}}（每个号码都写）。")


def rank_marked(llm: LLM, png: bytes, what: str, want: str, n: int) -> dict[int, float]:
    """标号提示（Set-of-Mark）：图上已经标好 1…n 号候选，让看图模型给每个打把握。问不到回空。"""
    try:
        raw = ask_json(llm, [Message("user", RANK_MARKED.format(n=n, what=what, want=want), images=(png,))],
                       temperature=0.1, think=False, max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return {}
    got = raw.get("scores") if isinstance(raw, dict) else None
    out: dict[int, float] = {}
    for k, v in (got or {}).items() if isinstance(got, dict) else []:
        if str(k).strip().isdigit() and isinstance(v, int | float) and 1 <= int(k) <= n:
            out[int(k)] = min(1.0, max(0.0, float(v)))
    return out


PICTURE = ("这是用户发来的一张图（截图、照片、表情包、文件的照片都有可能）。回答：{ask}\n"
           "只说图里真有的：上面写着的字照原样写，是什么东西就说是什么；看不清、图里没有的就直说，不要猜。")
PICTURE_ASK = "先一句话说这是什么图，再把上面要紧的内容（字、数字、人、东西）说清楚"
PICTURES = ("这是用户一起发来的 {n} 张图，按顺序是第 1 张到第 {n} 张。回答：{ask}\n"
            "说到哪张写「第几张」。只说图里真有的；看不清、图里没有的就直说，不要猜。")
PICTURE_MAX, MORE_MAX = 1500, 200  # 回答最长多少字；多一张图多给多少
MORE_WAIT = 10                     # 秒：多一张图多等多久


def see(llm: LLM, data: bytes | Sequence[bytes], ask: str = "") -> str:
    """用户发来的一张或几张图：照问的回答（没问就说清是什么图、上面有什么）；看不了给空。几张在同一次里看，能互相比。"""
    images = (data,) if isinstance(data, bytes) else tuple(data)
    n = len(images)
    try:
        words = (PICTURES if n > 1 else PICTURE).format(n=n, ask=ask.strip() or PICTURE_ASK)
        text = llm.chat([Message("user", words, images=images)],
                        temperature=0.1, think=False, max_seconds=WAIT * 2 + MORE_WAIT * (n - 1))
    except (LLMError, LLMTooLong, LLMUnavailable):
        return ""
    return str(text or "").strip()[:PICTURE_MAX + MORE_MAX * (n - 1)]
