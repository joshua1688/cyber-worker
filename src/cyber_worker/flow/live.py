"""助手的任务：先找能复用的流程，有就填上变量直接回放，没有才新建、边做边录、保存。全程在虚拟屏里，页面看直播。

流程 = 固定的步骤 + 会变的 {变量}。存下来的步骤就是回放时真正执行的步骤，编辑器里看到的也是它们。

这里不碰任何平台接口：虚拟屏、被操作的程序由外面传进来（macOS 的实现在 io/mac_live.py），
流程库也由外面传进来（studio/library.py）。还没接模型，所以现在只会用计算器做算术；
接上模型后，换掉「看懂指令」和「新建时怎么操作」，找流程、录步骤、回放这条路不变。
"""

from __future__ import annotations

import queue
import re
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from cyber_worker.engine import choice, cite, planner
from cyber_worker.engine import grit as effort
from cyber_worker.engine.chat import Hunch, echoes, wanted_length
from cyber_worker.engine.humanize import STICKER_MARK, plain, without_mark
from cyber_worker.engine.lessons import worth_learning
from cyber_worker.engine.links import complete_links
from cyber_worker.engine.ports.llm import cancel_on, meter_on
from cyber_worker.flow import kit, run_trace
from cyber_worker.flow import walk as walking
from cyber_worker.flow.agent.background_io import (  # noqa: F401
    DOUBLE_SEC,
    MOVE_TIME,
    BackgroundIO,
    _Gate,
)
from cyber_worker.flow.agent.base import (  # noqa: F401
    VARIABLE,
    Display,
    Driver,
    Library,
    LiveBusy,
    LiveCancelled,
    LiveError,
    Recorded,
    Rect,
    Target,
)
from cyber_worker.flow.agent.capture import (  # noqa: F401
    CAP_CPS,
    FRAME_GAP,
    SAVED_WAIT,
    TAIL_HOLD,
    TAIL_LAG,
    TAIL_MAX,
    CaptureMixin,
    record_title,
)
from cyber_worker.flow.agent.common import (  # noqa: F401
    DRAG_HOLD,
    DRAG_STEPS,
    GRAB_CHECK,
    NEW_TEXT_CHARS,
    NEW_TEXTS,
    PRESS_GAP,
    SETTLE,
    VIEWED_MAX,
    _human_drag,
    _on_screen,
    _shot,
    new_texts,
    off_screen,
    remember_viewed,
)
from cyber_worker.flow.agent.guards.progress import (  # noqa: F401
    _NO_EFFECT,
    _NOT_A_WAY,
    FAIL_GRACE,
    FAIL_NUDGES,
    FAIL_STOP,
    LOOK_ONLY,
    NO_CHANGE_LADDER,
    SAME_LADDER,
    _Attempts,
    _Stuck,
)
from cyber_worker.flow.agent.guards.screen import (  # noqa: F401
    _COUNTER,
    _DIGITS,
    _REREAD_ACTS,
    _SENTENCE,
    _STATUS,
    REDO_HELD,
    REREAD,
    REREAD_LOCAL,
    _Reread,
    _Revisits,
    _sentence,
    _StaleNotes,
)
from cyber_worker.flow.agent.jobs import (  # noqa: F401
    GAME_EVENT,
    THOUGHT_CHARS,
    THOUGHTS,
    WAIT_MAX_MS,
    WAIT_MS,
    JobControl,
    job_progress,
)
from cyber_worker.flow.agent.recording import (  # noqa: F401
    LOOKALIKE,
    _Recording,
)
from cyber_worker.flow.agent.secrets import (  # noqa: F401
    CODED,
    SECRET_KINDS,
    SECRET_REF,
    SHORT_SECRET,
    SecretsMixin,
    seal,
)
from cyber_worker.flow.agent.state import (  # noqa: F401
    ACTIVE,
    OBJECTIVE_MAX,
    OPS_KEEP,
    OPS_SHOWN,
    Job,
    Run,
    Step,
    fallback_objective,
    marker,
    retro,
    step_progress,
)
from cyber_worker.flow.agent.tools.app import (
    AppTools,
)
from cyber_worker.flow.agent.tools.flows import (  # noqa: F401
    FLOW_NAME,
    OPS,
    REPLAY_MARK,
    FlowTools,
    expected,
    same_number,
)
from cyber_worker.flow.agent.tools.game import (  # noqa: F401
    GAME_CMD,
    GAME_ROUNDS,
    GAME_ROUNDS_MAX,
    HIGHLIGHT_MOMENTS,
    GameTools,
)
from cyber_worker.flow.agent.tools.look import (  # noqa: F401
    _ASIDE,
    _CLAUSE_END,
    _CLICK_CHARS,
    _LABEL_TRIM,
    _VERB_HEAD,
    CELL_CLICKS,
    CHAR_SURE,
    LOOK_SWAPPED,
    MIN_BODY,
    PROBE,
    PROBE_PEAK,
    PROBE_SAME,
    REACH_PAD,
    SERVO_DONE,
    SERVO_MAX,
    STILL_DIFF,
    STROKE_KEYS,
    STROKE_NAMES,
    STROKE_SETTLE,
    SWAP_ROUNDS,
    SWAP_SETTLE,
    ZOOM_LABEL,
    ZOOM_MIN,
    ZOOM_OCR_SURE,
    ZOOM_PAD,
    ZOOM_SIDE,
    ZOOM_TIMES,
    LookTools,
    _chars_by_ocr,
    _same_named,
    _sure_text,
    label_of,
    with_verb,
)
from cyber_worker.flow.agent.tools.look_image import (  # noqa: F401
    BOUNCE_SAME,
    DRAG_FIT,
    LINE_SLACK,
    LOOK_SAME,
    LOOK_SIDE,
    SIDES,
    TIGHT_DIFF,
    ZOOM_DIRECT,
    _behind,
    _best_fit,
    _beyond,
    _blocked_side,
    _bounced,
    _cell_has,
    _cell_rect,
    _cell_spot,
    _covers,
    _edges,
    _find_near,
    _fit_into,
    _grown,
    _ink_note,
    _look_of,
    _own_box,
    _piece,
    _same_look,
    _spot_of,
    _tight,
    _toward,
)
from cyber_worker.flow.agent.tools.media import (  # noqa: F401
    _VIDEO_WORDS,
    _WEB_LINK,
    ANALYSED_SHOWN,
    AROUND_AFTER,
    AROUND_BEFORE,
    AROUND_MAX,
    BACKFILL_QUIET,
    BACKFILL_TICK,
    BRIEF_MAX,
    EDIT_CMD,
    EDIT_KINDS,
    FETCH_CMD,
    HIT_ROWS,
    HIT_SAID,
    HUMAN_CHECK,
    HUMAN_CHECK_HINT,
    LYRICS_LABEL,
    SPAN_SAID,
    VIDEO_CMD,
    VIDEO_OUT,
    VIDEO_ROW_MAX,
    MediaTools,
    around,
    brief_text,
    clock,
    edit_card,
    fetch_text,
    name_clue,
    name_key,
    pick_label,
    recording_named,
    span_said,
    speech_clue,
    url_label,
    video_card,
    video_row,
)
from cyber_worker.flow.agent.tools.read import (  # noqa: F401
    _CHROME_LINE,
    _CLOCK,
    _DATE,
    _DAY_WORD,
    _FOLD,
    _LOADING,
    _NOT_FOLD,
    BLIND_CHARS,
    CLIPBOARD_MAX,
    COUNT_NOTE,
    EDGE_CHARS,
    END_MARK,
    ETA_FROM,
    EXTRACT_LABEL,
    KEY_GAP,
    LOAD_WAIT,
    LONG_MAX,
    LONG_STILL,
    READ_ALL_MAX,
    READ_TICK,
    SETTLE_POLL,
    WAIT_POLL,
    ReadTools,
    _entries,
    _head_after,
    between,
    blind,
    both_ends,
    card_progress,
    content_lines,
    day_of,
    estimate,
    keep_in_order,
    merge_screen,
    range_report,
    read_progress,
    time_order,
)
from cyber_worker.flow.agent.tools.screen import (  # noqa: F401
    _OPEN_VERB,
    _RESET,
    _SUBMIT_LIKE,
    ACTIVE_MAX,
    ALREADY_CLEAR,
    BLIND,
    EDGE,
    EDGE_AMOUNT,
    EDGE_LOADS,
    EDGE_NAMES,
    GLIDE_KEYS,
    LOAD_SETTLE,
    NAV_KEYS,
    NOT_FOUND,
    QUIT_NOTE,
    SCREEN_GENERAL,
    TOGGLE_OFF,
    TOGGLE_ON,
    TONES,
    TYPE_GAP,
    TYPE_MAX,
    WAIT_MAX,
    WATCH,
    WATCH_QUIET,
    ScreenTools,
    _same_thing,
    centred,
    place,
    relocated,
    said_names,
    target_moved,
    tone_of,
    unmark,
)
from cyber_worker.flow.agent.tools.show import (  # noqa: F401
    LINK_MAX,
    MARK_FADE,
    MARK_FIND,
    MARK_MAX,
    MARK_MIN,
    MARKS_MAX,
    MOMENT_R,
    READ_CPS_CJK,
    READ_CPS_LATIN,
    ROW_TITLE,
    ShowTools,
    reading_time,
    web_link,
)
from cyber_worker.flow.agent.tools.web import (  # noqa: F401
    AD_FRAME,
    CARD_ITEM_MAX,
    CARD_ITEMS,
    CARD_NAMES,
    CRAWL_GAP,
    CRAWL_TOLD,
    FILE_START_WAIT,
    FILES_TICK,
    FILES_WAIT,
    LINK_ROWS,
    LINKS_TOLD,
    LIST_CARRY,
    LIST_KEEP,
    LIST_NAME,
    LIST_OTHER,
    LIST_OTHER_SHOW,
    LIST_SHOW,
    LIST_TEXT_UPTO,
    READ_MAX,
    SEARCH_EACH,
    SEARCH_SHOWN,
    SHOWN_CARDS,
    SHOWN_RUNS,
    WebTools,
    card_line,
    file_row,
    hls_url,
    human_size,
    kind_word,
    list_row,
    list_text,
    main_items,
    short_link,
)
from cyber_worker.flow.cycle_guard import CycleGuard
from cyber_worker.flow.media import library
from cyber_worker.flow.verify import Verifier
from cyber_worker.flow.workers import SHORT_MAX, Worker, short_of

LINGER = 0.5  # 做完以后虚拟屏再留多久，让最后一帧是结果
WARM_WAIT = 15.0  # 要开程序时，先建的虚拟屏最多再等它多久
# 一句话里有这些字，多半要动手：先把虚拟屏建上（问问题、聊天不建）
_HANDS = re.compile(r"打开|启动|玩|点击|点开|点一下|按一下|发(?:给|送|一条|消息)|回复|搜|填|输入|算一下|计算"
                    r"|查一下|关掉|关闭|删掉|删除|改成|下载|上传|播放|登录|拼好|下棋|用.{1,8}(?:算|搜|发|打开|填|写)")
NOT_PLAIN = {"enter", "return", "回车", "esc", "escape"}
SINGLE_PRESSES = 4  # 连着单按这么多下（多是游戏），提醒一次可以一次规划几步
BATCH_HINT = ("已经一下一下做了好几次。规则清楚、接下来几步都确定时（前面的路看得到、推出了好几个安全的格子），"
              "用 steps 一次连着做完，做到下一个要重新判断的地方为止；看不清才一步一步试")
HOLD_NOTE = "要发出去之前，用户又说了话：这一步先没做。先看用户补充的话，按新的要求重新决定"
_COUNTED = re.compile(r"一共读到 (\d+) 段")
_TOTAL = re.compile(r"(?:一共|总共|共计|共有|全部|所有|共)\s*(\d+)\s*(?:条|个|篇|则|楼)")
HISTORY = 6  # 记住最近几轮对话，「再来一个」才听得懂
TRANSCRIPT = 200  # 聊天窗里的记录最多留多少条（只在内存里：程序重启就清空）
AGENT_STEPS = 60  # 模型一次任务问到这么多次以后，要一直有进展才接着问：读长评论要翻很多次；原地打转由 _Stuck 拦
AGENT_STEPS_MAX = 200  # 有进展也到此为止
PROGRESS_WITHIN = 10  # 最近这么多次里看到过新东西（新的字、新走到的格子）就算还有进展
ANSWER_WAIT = 600.0  # 问了用户，最多等多久
NO_ANSWER_NOTE = "等了一阵没等到你回答，这件事先停在这儿；想接着做再跟我说"
MISSES_OFF = 2  # 回放连着失败几次就不再用
MAX_QUESTIONS = 3  # 一件事最多问用户几次
_NUMBER = re.compile(r"\d[\d,.]*\d|\d{2,}")

_EXPR = re.compile(r"(\d+(?:\.\d+)?)\s*([+\-*/×÷xX])\s*(\d+(?:\.\d+)?)")


def replay_note(name: str, inputs: dict) -> str:
    """记一次回放，写明这次填了什么：模型靠它分清这次做没做，同样的内容不做第二遍。"""
    filled = "，".join(f"{k}={v}" for k, v in inputs.items())
    return f"回放流程「{name}」（{filled}）"


Tools = tuple[Display, Target]


def cv2_absdiff(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.absdiff(a, b)


MOVE_GAP = 0.04  # 按着挪的位置最多每这么多秒记一条（中间的只留最新的）


REPEAT_PROGRESS = 5  # 一口气做这么多步以上，卡片上才写「第 i / n 步」


# 一看就要动手的：不走闲聊的短路，直接按完整流程想
_INPUT = re.compile(r"(?i:https?://)|(?i:\.(?:mp4|mov|mkv|webm|avi|m4v))\b")  # 链接、视频文件：格式上就看得出要动手


# 接着上一件事说的：「再算21~50」「接着做」「然后发给张三」「那换成 B 口」
_GO_ON = re.compile(r"^\s*(?:再|接着|继续|然后|还|顺便|那|也|又)|再(?:来|做|算|查|发|开|点|试|弄|搞|跑)")


WHY_MAX = 40  # 换掉的策略记下的结果最多几个字（之后每一步告诉模型）


HANDBACK_SHOWN = "✋ 交还给助手"  # 聊天里你那一句：交还在你这边显示的样子
HANDED_BACK = "我自己操作完了，交还给你：先看一眼现在的画面，从这里接着做。我刚才在里面输入的内容你看不到，也不用问"


def goes_on(text: str, last_was_task: bool) -> bool:
    """上一件是动手干活的，这句又像接着说的：交给完整的规划接着做，不走闲聊短路（短路会直接心算、编个结果给你）。"""
    return last_was_task and bool(_GO_ON.search(text))


FIND_INLINE = 5  # find 找到这么多处以上，就把每一处的字直接交给模型
FIND_SHOW = 300  # find 一次最多交回多少处
ATTACH_HINT = "要把这些原样给用户：finish 写 attach: \"found\"，result 只写一两句说明，程序把找到的全部原文附在后面，不用你抄"
OFF_SCREEN = {"read_clipboard", "write_clipboard",
              "finish", "fail", "ask_user", "to_review", "app_query", "app_do", "calc", "wait_agent", "job_kill",
              "video_download", "video_brief", "video_edit", "video_find", "show", "web_search", "web_fetch", "web_list"}

FINISHED_KEEP = 30.0  # 做完的帮手在帮手栏里再留多久（页面拿到结果就够了）
STOP_REPLY = "好，这就停"
STOP_TYPE, STOP_LAG = 0.05, 1.0  # 叫停后先说完再停：气泡每个字打多久（同页面 linger）+ 页面拿到这句的余量（秒）


def _same_program(target: str, programs: set[str]) -> bool:
    t = target.casefold().removesuffix(".app")
    return any(t == p.casefold().removesuffix(".app") for p in programs)


def tasky(text: str, operations=()) -> bool:
    """格式上就看得出要动手：带链接、视频文件，或者点了现成流程的名字。别的（打开、算、记住、改设置……）
    交给闲聊短路按意思判断，它判断要动手会转回来；关键词会误判（「几点开始」里有「点开」）。"""
    if wanted_length(text):  # 要写长文（「1500字的故事」）：内容里提到程序、软件也是写作，先走闲聊短路
        return False
    if _INPUT.search(complete_links(text)):
        return True
    return any(op.name and op.name in text for op in operations)


def with_sticker(answer: str, sticker: dict | None) -> str:
    """最近的对话里记上发了哪张表情包（图上的字）、放在哪，模型下一句知道自己刚发过什么。"""
    if not sticker or not sticker.get("src"):  # 没发图（只是问要不要下模型）
        return without_mark(answer)
    said = f"（发了表情包「{sticker.get('alt', '')}」）"
    if STICKER_MARK in answer:
        return answer.replace(STICKER_MARK, said).strip()
    return f"{answer}{said}".strip()


def shown_cards(cards: list[dict]) -> str:
    """这次给用户看过的卡片，一句话记进对话历史：接着说「把图也加上」「第三个是什么」才知道指的是哪张。"""
    out = []
    for c in cards:
        if c.get("kind") != "show":
            continue
        view = c.get("view")
        items = ([r.get("text") for r in c.get("rows") or []] if view == "list"
                 else [" / ".join(row) for row in c.get("cells") or []] if view == "table"
                 else [g.get("title") for g in c.get("groups") or []] if view == "grid" else [])
        items = [str(x) for x in items if x]
        pics = view in ("grid", "image") or any(r.get("image") or r.get("cover") for r in c.get("rows") or [])
        pics = "带图" if pics else "没带图"
        line = f"（给用户看了一张{planner.SHOW_NAMES.get(view, '卡片')}「{c.get('heading') or ''}」，{pics}"
        if items:
            line += f"，{len(items)} 项：" + "、".join(items[:8]) + ("……" if len(items) > 8 else "")
        out.append(line + "）")
    return "".join("\n" + x for x in out)


def past(snapshot: dict) -> dict:
    """做完的任务留进聊天记录的样子：画卡片和回答用得上的，不要光标轨迹、框这些只给直播窗用的。"""
    keep = ("name", "think", "action", "hit", "failed")
    return {**snapshot, "live": False, "marks": [], "window": None, "ops": [],
            "steps": [{k: s[k] for k in keep} for s in snapshot["steps"]]}


def parse_sum(text: str) -> tuple[str, str, str] | None:
    """从一句话里认出算式：（第一个数, 运算符, 第二个数）。认不出返回 None。"""
    m = _EXPR.search(text)
    return (m.group(1), m.group(2), m.group(3)) if m else None


# 列表的序号（行首「14.」「14、」「14）」、「第 14 条」）是回答自己编的号，不是从页面上读来的数
_ORDINAL = re.compile(r"(?m)^[ \t>*\-]*\d+\s*[.、)）:：](?!\d)|第\s*\d+\s*[条项点个]")


# 回答指着别处：「都在下面」「如下」「往上翻」「👇」
_POINTS = re.compile(r"(?:在|见|列在|放在|写在|附在|往)(?:下面|下方|下边|上面|上方|上边|上翻)|如下[:：]?\s*$|👇|⬇️")


_CLICK_HINT = re.compile(r"点(?:一下|开)?(?:标题|链接|网址|卡片|这里|上面|下面)"
                         r"(?:就|即可|就能|就可以)?(?:能|可以)?(?:打开|看到?|跳过去)")
_CLAUSE = re.compile(r"[^，,。！？!?；;\n]+[，,。！？!?；;]?|\n")


def drop_pointers(answer: str) -> str:
    """回答后面跟着卡片时，去掉指位置的小句（「列在上面了」「点标题就能打开」）：卡片放在哪、怎么点是页面的事，
    模型常说错（卡片其实在回答下面，标题也不能点）。去完什么都不剩就原样返回。"""
    kept = [c for c in _CLAUSE.findall(answer) if c == "\n" or not (_POINTS.search(c) or _CLICK_HINT.search(c))]
    out = "".join(kept).strip()
    if not out:
        return answer
    return re.sub(r"[，,；;]$", "。", out)


def gives_nothing(answer: str) -> bool:
    """回答说内容在上面 / 下面，自己又只有一两行：东西没给出来。"""
    lines = [x for x in answer.splitlines() if x.strip()]
    return bool(_POINTS.search(answer)) and len(lines) < 3


def unseen_numbers(answer: str, read: list[str]) -> list[str]:
    """回答里的数（两位以上）在读到的内容里有没有。算出来的结果要显示在屏幕上才算。列表序号不算。"""
    material = "".join(read).replace(",", "").replace(" ", "")
    return [n for n in dict.fromkeys(_NUMBER.findall(_ORDINAL.sub(" ", answer))) if n.replace(",", "") not in material]


# 说做完了：画面上却还写着「还空着 10 格」「剩余 3 个」—— 没做完就交差，比做不成还糟
_DONE_CLAIM = re.compile(r"(?:都|全|已经?|已)(?:部|都)?(?:完成|做完|填完|填好|拼好|走完|处理完|搞定)"
                         r"|全部正确|全对|通关|完成了|做完了|填完了|拼好了")
_LEFT = re.compile(r"(?:还|仍|尚)(?:有|剩|空着|差|没\S{0,2}|未\S{0,2})?\s*(\d+)\s*(?:格|个|步|处|项|题|条|张|关|块|次)"
                   r"|(?:剩余|剩下|未完成|待完成)[：:\s]*(\d+)")


_FINISHED = re.compile(r"你赢了|完成[！!了]|已完成|通关|全部正确|胜利|大功告成")


def left_on_screen(answer: str, screen: list[str]) -> str:
    """要交差了，画面上却还写着没做完的数（大于 0）：返回那段字，好告诉模型。
    说了「做完了」的一定要核对；没说也核对（回答只有几个字、像「占位」这样的也算交差）。"""
    del answer  # 只要是交差（finish）就核对；照实说没做完的该用 fail
    if any(_FINISHED.search(text) for text in screen):  # 画面上已经写着做成了（「你赢了！」）：「还剩 5 张」是对手的，不是没做完
        return ""
    for text in screen:
        for m in _LEFT.finditer(text):
            if int(m.group(1) or m.group(2)) > 0:
                return m.group(0).strip()
    return ""


_CHANGED = re.compile(r"改成|换成|改为|换为|不要.{0,6}要")


_MOVE_KEYS = {"up", "down", "left", "right", "arrowup", "arrowdown", "arrowleft", "arrowright", "w", "a", "s", "d", "space"}
MOVES_ONLY = 8  # 这么多步以上全是方向键：是这一局的走法，下次地图一变就不对，不存流程，也省下整理和判断的时间


def just_moves(steps: list[Recorded]) -> bool:
    return len(steps) >= MOVES_ONLY and all(s.key.casefold() in _MOVE_KEYS and not s.box for s in steps)


def typed_stale(one: dict, variables: dict, task: str, steers: list[str]) -> str:
    """用户中途说了「改成……」，要输入的却还是一开始说的内容：返回那段旧内容，没有就返回空。"""
    if not isinstance(one, dict) or one.get("tool") != "type" or not any(_CHANGED.search(x) for x in steers):
        return ""
    args = one.get("args") or {}
    values = {**variables, **(args.get("inputs") if isinstance(args.get("inputs"), dict) else {})}
    text = re.sub(r"\{([^{}]+)\}", lambda m: str(values.get(m.group(1), m.group(0))), str(args.get("text", ""))).strip()
    if len(text) < 2 or text not in task or any(text in x for x in steers):
        return ""
    return text


def typed_unseen(one: dict, variables: dict, read: list[str]) -> list[str]:
    """要打进去的数（单号、金额）在这次读到 / 用户说过的内容里没有：多半是模型自己编的。"""
    if not isinstance(one, dict) or one.get("tool") != "type":
        return []
    args = one.get("args") or {}
    values = {**variables, **(args.get("inputs") if isinstance(args.get("inputs"), dict) else {})}
    text = re.sub(r"\{([^{}]+)\}", lambda m: str(values.get(m.group(1), m.group(0))), str(args.get("text", "")))
    return unseen_numbers(text, read)


def _submits(one: dict, seen: dict) -> bool:
    """这一步会把东西发出去 / 提交出去：点「发送」「发表」这类按钮，或按回车。"""
    if not isinstance(one, dict):
        return False
    args = one.get("args") or {}
    if one.get("tool") == "press_key":
        return str(args.get("key", "")).strip().casefold() in NOT_PLAIN - {"esc", "escape"}
    if one.get("tool") != "click":
        return False
    target = str(args.get("target", ""))
    return bool(_SUBMIT_LIKE.search(seen.get(target, target)))


def _plain_key(one: dict) -> bool:
    """连按时可以不等画面的键：组合键可能是复制粘贴，回车可能发出去，都要看结果。"""
    if not isinstance(one, dict) or one.get("tool") != "press_key":
        return False
    key = str((one.get("args") or {}).get("key", "")).strip().casefold()
    return bool(key) and key not in NOT_PLAIN and ("+" not in key or key == "+")


@dataclass
class _Sub:
    """一次多步里的一步。"""

    tool: str
    args: dict
    think: str
    quick: bool = False  # 连按里不是最后一下：只按，不等画面


MISMATCH_NOTE = ("提醒：刚才这一下和预想的不一样。先别照原来的打算接着做、也别只改一点点再来一遍：先重新看一眼，"
                 "把刚才认定的东西再确认一次（点的是不是那个、要对准的在哪、焦点在哪、题目和画面上的说明要的是什么），"
                 "认错了就按新认的做")
MISMATCH_GAP = 4  # 最近这几行里已经提醒过就不再说
SCREEN_ACTS = planner.BATCH_TOOLS | {"drag_look", "steps"}  # 在画面上动手的工具（打开程序、回放流程、改设置失败不是认错了东西）


def _mismatch(result: str) -> bool:
    """做了、结果和预想不一样，要回头确认刚才认的东西。只是画面没变另有 _Stuck 管（多半是没点上，可以再点）；
    工具自己报错没做成（「失败：……」）不是认错了东西。"""
    return bool(_NO_EFFECT.search(result)) and not result.endswith("（画面没有变化）") and "失败：" not in result


def _uses(steps: list[Recorded], variable: str) -> bool:
    return any(f"{{{variable}}}" in s.text for s in steps)


class LiveRunner(LookTools, ReadTools, WebTools, MediaTools, GameTools,
                 AppTools, ShowTools, JobControl, CaptureMixin, SecretsMixin,
                 ScreenTools, FlowTools):
    """助手（总管）和它的帮手：一件事一个帮手，可以同时有几个在干（各用各的虚拟屏）。
    页面轮询 state() 和 frame()（都是正看着的那个帮手的），version 变了才取。"""

    def __init__(self, make: Callable[[], Tools] | None, library: Library | None = None, *,
                 sleep: Callable[[float], None] = time.sleep, cancel_error: type[Exception] = LiveCancelled,
                 agent: Callable[[], tuple[Display, Driver]] | None = None, plan: Callable | None = None,
                 judge: Callable[[str, str], str] | None = None, learn: Callable[[list[str]], None] | None = None,
                 read_text: Callable[[np.ndarray], str] | None = None,
                 tidy: Callable[[str, list[str], tuple[str, ...]], list[int] | None] | None = None,
                 lessons: Callable[[str, list[str]], None] | None = None,
                 review: Callable[..., int] | None = None,
                 chat: Callable[[str, tuple, str], str | None] | None = None, quiet: float = 8.0,
                 reach: Callable[[str, tuple, str], str | None] | None = None,
                 record: Callable[[dict], None] | None = None,
                 motion: Callable[[], bool] = lambda: False, game: Callable[[], dict | None] | None = None,
                 route: Callable[[str, list[dict], tuple], object] | None = None,
                 icons: dict[str, str] | None = None) -> None:
        self._route = route  # 总管：几个帮手在干活时，新说的一句交给谁、停哪个、还是另派一个（engine/coordinator）
        self._icons = icons or {}  # 帮手种类 → 帮手栏上的图标
        self._game = game  # 实时游戏交给游戏智能体（cyber_worker.game，子进程）：给它的环境变量；None = 这里交不了
        self._motion = motion  # 「显示操作效果」开着：光标按规划的路线游过去，到了才按
        self._record = record  # 一件事做完，把每一步用了多久交出去存起来
        self._reach = reach  # 主动找你说一句（问候、关心）：页面看时机，这里问模型
        self._chat = chat  # 闲聊走短路：只带很短的说明问一次，是闲聊就直接回；要动手、拿不准返回 None，走完整流程
        self._quiet = quiet  # 后台整理（记忆、经验）等你这么久不说话再做，不挡你的下一句
        self._said_at = 0.0
        self._read_text = read_text  # 认字：控件读不到的程序（比如微信）靠它看画面
        self._make = make
        self._agent_tools, self._plan = agent, plan  # 模型操作用的程序和规划（engine/planner），由外面传进来
        self._judge, self._learn = judge, learn  # 办没办成（只从办成的里学）、从用户的话里记东西
        self._tidy = tidy  # 录下的步骤哪些值得存：走错的、下次不对的不进流程
        self._lessons = lessons  # 走过弯路的：整理成这个程序的经验，下次少犯错
        self._review = review  # 模型自己写的内容放进待审队列，用户点了才发
        # 帮手：每件事一个，状态各管各的。干活的线程只认自己那个（_local），页面接口落在 _focus 那个上
        self._workers: dict[str, Worker] = {}
        self._focus: str | None = None
        self._worker_seq = 0
        self._idle = Worker("w0")  # 还没有帮手时的空位：state() 照样回 None
        self._local = threading.local()
        self._persona = ""
        self.grit = effort.DEFAULT  # 人格的勤奋（1–10），页面每次发话时带来
        self.keep_display = False  # 设置 › 录制与执行 › 任务结束后保留虚拟显示器（工作室按设置给，默认留着）
        self.handback_url = ""  # 交还给助手的接口（工作室按自己的地址给）：助手的浏览器上「交还给助手」点了访问它
        self.recording: dict | None = None  # 设置 › 录像与直播：{root, enabled, max_gb}；None = 不录（工作室按设置给）
        self.notify: Callable[[str, dict], None] | None = None  # 通知事件（event kind, payload）：工作室接到推送渠道
        self.scene = None  # 直播场景源（flow/broadcast/scene.SceneFeed）：推流用；录像录各帮手自己的屏
        from cyber_worker.flow.broadcast.audio import AudioBus
        self.audio = AudioBus()  # 声音总线：游戏声音、操作音效 → 录像、推流
        self.speech_models: Path | None = None  # 语音识别模型放哪（工作室给 user_data/models/speech）
        self.llm_env: Callable[[], dict | None] | None = None  # 设置里的模型交给子进程用的环境变量（自动剪辑问说错重来）
        self.model_of: Callable[[], dict] | None = None  # 现在用的模型 {name, icon}：工作室按设置 › 模型服务给
        self.on_edit: Callable[[], None] | None = None  # 自动剪辑剪好了一个：告诉视频页刷新「剪好的视频」
        self.sound_on: Callable[[], bool] = lambda: True  # 「操作音效」开着：录像里有点击、打字声（工作室按设置给）
        self.video_dir: Path | None = None  # 视频帮手下载、分析的视频放哪（工作室给 user_data/videos）
        self.parse_file: Path | None = None  # 设置 › 解析服务 的地址列表（user_data/parse_services.json）
        self.inbox = None  # 助手浏览器的下载（browser_downloads.Inbox）：网页发起的下载、download_file 下的
        self.downloads = None  # 视频页的下载队列（DownloadQueue 或返回它的函数）：助手下的视频也排在那里，两边进度一致
        # 视频分析做完写总结：(视频名, 分镜) → {overall, parts} 或 None（工作室接上 engine/video_summary）
        self.summarize: Callable[[str, list[dict], float], dict | None] | None = None
        self.fix_speakers: Callable[[list[dict]], dict[int, int]] | None = None  # 按台词核对说话人（工作室接模型）
        self.name_speakers: Callable | None = None  # 定每个声音的叫法（看画面、补「男」「女」、重名补画面特征；工作室接模型）
        self.locate_many: Callable[[bytes, list], list] | None = None  # 一次框出几样东西（按看到的拖）
        self.locate_all: Callable[[bytes, str], list] | None = None  # 按看到的点：放大的那块图 + 要点什么 → 所有符合的框
        self._verifier: Verifier | None = None  # 统一核对（flow/verify.py）：第一次用时造
        self.same_cell: Callable | None = None  # 程序拿不准时问模型：点前点后两张小图 → 还是那张（True）/ 换了（False）
        self.pick_cells: Callable | None = None  # 格子题：标了编号的图 + 题目 + 几格 → 含有它（哪怕一部分）的格子编号
        self.ocr: Callable | None = None  # 认字的小模型（图 → 一行一个框，带把握）：放大看字时先用它
        self.look: Callable[[bytes, str], str] | None = None  # 放大看：放大的那块图 + 想看清什么 → 模型看到的（工作室接模型）
        self.locate: Callable[[bytes, str], tuple | None] | None = None  # 放大前定位：整个窗口的截图 + 要看什么 → 框（0–1）
        self.find_moment = None  # 在分析过的视频里找片段（engine/video_find.find，工作室接上模型）
        self._suggested: set[str] = set()  # 提过的建议：不再提第二遍
        self.answered_as = ""  # 刚才那句回答在聊天里怎么写（回序号时写选的那一项）
        self.web = None  # 上网查（engine/ports/web.WebLookup）：后台搜、后台读网页，不碰用户的浏览器；没接上就说用不了
        self.clipboard: tuple[Callable[[], str], Callable[[str], None]] | None = None  # 剪贴板（读, 写）：各平台自己接
        self.extract: Callable[[str, str], tuple[str, bool]] | None = None  # 抽取内容（页面文字, 要什么）→（挑到的, 看完了没有）
        self.see = None  # 本机图片向量模型（infra/vision/dino.Dino）：点过的那一块是整块换了新内容还是只打了勾；没有就比像素
        self.make_see = None  # 造它的办法（模型下好了才造：设置 › 功能组件里刚下好的，不用重启就用上）
        self.embed = None  # 本机图文向量模型（infra/vision/clip.Clip）：按画面找人找物先用它挑候选；没有就一张张看网格图
        self.make_embed: Callable[[], Any] | None = None  # 画面搜索模型刚下好：用它建一个
        self.models = None  # 本机小模型的架子（infra/models.Shelf）：缺哪个、下哪个；None = 不管（测试）
        self._skip_models: set[str] = set()  # 这次启动里你说过先不下的模型：不再追着问
        self._list_files: dict[str, str] = {}  # 下载卡片上抓取清单那一行的编号 → 表格路径
        self._lists: list[dict] = []  # 最近抓的清单（新的在后）：{title, url, at, items: [(标题, 链接)], total, file}
        self._found: dict[str, dict] = {}  # 每个视频里找全过的（视频文件夹 → 找什么 → 全部镜头）：接着问同一个人直接用，不重找
        self._last_listed: list[str] = []  # 最近一张卡片列的是哪几个视频：接着说「加个图」写 videos: ["last"] 就是它们
        self._last_brief: Path | None = None  # 对话里最近用到的视频（分析、找片段、给用户看）：追问没说哪个视频时默认它
        # 选择题选好了：(情况, 选的那项, 原话) → 学偏好（工作室接上 engine/choice.Habits + 记忆）
        self.chose: Callable[[str, str, str], None] | None = None
        self.overruled: Callable[[str, str], None] | None = None  # 照偏好做的事被你中途改了：(情况, 你说的话)
        self.on_memo: Callable[[list[dict]], None] | None = None  # 记忆改了：推给页面（工作室接上 hub）
        # 每个帮手自己的直播场景（录像用）：scene_for(帮手编号, 大小) → 场景源（start/frame/frame_at/stop），
        # 只显示这个帮手、永远是全屏直播的排版；None = 录像录它的虚拟屏原画面、程序自己画光标（不是 macOS 时）
        self.scene_for: Callable[[str, tuple[int, int] | None], Any] | None = None
        self._kept: dict | None = None  # 上一件事留下的虚拟显示器、程序、取画面的线程：下一件事接着用
        self._last_was_task = False  # 上一件是动手干活的（不是闲聊）：接着说的话也当干活
        self._history: list[tuple[str, str]] = []
        self.actions = None  # 软件操作清单（studio/actions.Registry）：工作室给，助手的 app_query / app_do 用
        self._transcript: list[dict] = []  # 这次启动以来聊天窗里的每件事（做完的任务、它主动说的话），换页、刷新时页面照着重画
        self._queued: list[tuple[str, str]] = []  # 它在想怎么回你时你又说的话：回完一句接着回下一句
        self._video_queue: list[tuple[str, str]] = []  # 视频帮手忙时又来的视频活（文字, 说话方式）：先来先做
        self.queued_as, self.queued_place = "", 0  # 排队那句轮到时用的文字；排在第几个（视频的队，正在做的算第 1 个）
        self._prev: dict | None = None  # 接着做下一句时，上一句做完的样子
        self.spoken_sticker: dict | None = None  # 那句配的表情包
        self.spoken_suggest = ""  # 那句后面猜你接下来会说的
        self.spoken = ""  # 总管自己回你的那句（say 返回 "answered" / "asked" 时）
        self.spoken_options: list[dict] = []  # 那句里让你挑的几种做法
        self._asked: tuple[str, list[dict]] = ("", [])  # 总管反问时你原来那句话和让你挑的做法：你挑了就连同原话一起处理
        self._library = library
        self._sleep = sleep
        self._cancel_error = cancel_error
        self._lock = threading.Lock()
        self.version = 0

    def _emit(self, kind: str, **payload) -> None:
        """发一条通知事件；没接推送或推送出错都不影响任务本身。"""
        if self.notify is not None:
            with suppress(Exception):
                self.notify(kind, payload)

    # ---------- 帮手 ----------
    @property
    def _w(self) -> Worker:
        """当前这个帮手：干活的线程是它自己那个，别的线程（页面接口）是正看着的那个。"""
        return getattr(self._local, "worker", None) or self._workers.get(self._focus or "") or self._idle

    def _bound(self, worker: Worker, fn: Callable, *args) -> Callable[[], None]:
        """在另开的线程里替这个帮手干活：线程里的 self._run、self._inbox 这些都是它的。"""
        def go():
            self._local.worker = worker
            fn(*args)
        return go

    def _proxy(name: str):  # 类里用的小工具：把 self._xxx 转到当前帮手的 xxx
        return property(lambda self: getattr(self._w, name), lambda self, v: setattr(self._w, name, v))

    _run = _proxy("run")
    _inbox = _proxy("inbox")
    _cancel = _proxy("cancel")
    _jobs = _proxy("jobs")
    _notices = _proxy("notices")
    _job_seq = _proxy("job_seq")
    _map = _proxy("map")
    _step_began = _proxy("step_began")
    _acting = _proxy("acting")
    _glider = _proxy("glider")
    _frame = _proxy("frame")
    del _proxy

    @property
    def frame_version(self) -> tuple[str, int]:
        """正看着的那个帮手的画面换到第几帧：换了看哪个帮手也算变了。"""
        w = self._w
        return w.id, w.frame_version

    def _busy(self) -> list[Worker]:
        """正在干活的帮手（先问到你的、正看着的、最近有动静的排前面）。调用时要拿着 _lock。"""
        busy = [w for w in self._workers.values()  # 正在停的不再接话
                if w.run and w.run.status in ACTIVE and not w.cancel.is_set() and not w.stopping]
        return sorted(busy, key=lambda w: (w.run.status != "waiting", w.id != self._focus, -w.last_activity))

    def _prune(self) -> None:
        """做完的帮手留一会儿（页面要拿到它的结果），再从帮手栏里去掉。调用时要拿着 _lock。"""
        now = time.monotonic()
        busy = lambda w: bool(w.run and w.run.status in ACTIVE)  # noqa: E731
        # 帮手栏最左边（最早的那个）= 主助手的完整记录；另派的做完了先留着（打勾，没看过的带小圆点），
        # 你看过、又点去别的窗口才并回去；主助手只要还有别的留着就也留着，是回到完整记录的入口
        first = next(iter(self._workers), None)
        sides = any(w.side and (busy(w) or not w.merged) for w in self._workers.values())
        self._workers = {k: w for k, w in self._workers.items()
                         if busy(w) or k == self._focus
                         or (not w.merged if w.side else (now - w.ended_at < FINISHED_KEEP or (k == first and sides)))}

    def _card(self, w: Worker) -> dict:
        last = w.run.steps[-1].name if w.run and w.run.steps else ""
        return {"id": w.id, "kind": w.kind, "short": w.short, "title": w.title, "icon": w.icon,
                "status": w.run.status if w.run else "", "progress": last, "focus": w.id == self._focus,
                "seen": w.seen, "side": w.side,
                "run": w.run.snapshot() if w.run and w.id != self._focus else None}

    def worker_steps(self) -> tuple[str, dict[str, list]]:
        """（正看着的帮手, {帮手: (这件事的步骤, 做过的操作)}）：直播按正看着的那个合成操作音效。"""
        with self._lock:
            return self._focus or "", {w.id: (list(w.run.steps), list(w.run.ops)) for w in self._workers.values()
                                       if w.run is not None}

    def take_over(self, worker: str = "") -> str:
        """你来操作（take over）：这个帮手正在用的窗口挪到你的屏幕上、放到最前面，它停下来不问模型、不看画面，
        等你交还。worker 空 = 正看着的那个。返回程序名；没在干活、没有窗口抛 LiveError。"""
        with self._lock:
            w = self._workers.get(worker or self._focus or "")
            if w is None or w.run is None or w.run.status not in ACTIVE:
                raise LiveError("现在没有在干活的帮手")
            if w.run.taken:
                return ""
            driver = w.driver
        if driver is None or not hasattr(driver, "lend"):
            raise LiveError("它现在没有打开的窗口，没什么可以交给你操作的")
        back = f"{self.handback_url}?worker={w.id}" if self.handback_url else ""
        name = driver.lend(back)
        with self._lock:
            w.run.taken = True
            self.version += 1
        return name

    def hand_back(self, worker: str = "") -> bool:
        """你操作完了，交还给助手：窗口挪回它的虚拟屏，它先看一眼现在的画面再接着做（在等你回答的，这就是回答）。"""
        with self._lock:
            w = next((x for x in ([self._workers.get(worker)] if worker else list(self._workers.values()))
                      if x is not None and x.run is not None and x.run.taken), None)
            if w is None:
                return False
            driver = w.driver
        try:
            if driver is not None and hasattr(driver, "take_back"):
                driver.take_back()
        finally:
            with self._lock:
                run = w.run
                run.taken = False
                asked = run.status == "waiting"
                run.told += 1
                # 聊天里是你的一句短话（每交还一次一条气泡，思考链从这里接新卡片），交给它的是 HANDED_BACK
                run.talk.append({"you": HANDED_BACK, "shown": HANDBACK_SHOWN, "at": len(run.steps), "heard": asked,
                                 "reply": "", "answer": True, "q": run.note if asked else ""})
                self.version += 1
            w.inbox.put(HANDED_BACK)
        return True

    def _hold(self, run: Run) -> None:
        """你在操作：不问模型、不动手（窗口在你的屏幕上），等你交还；叫停照样停。"""
        while run.taken:
            self._check()
            time.sleep(0.2)

    def focus(self, worker: str) -> bool:
        """页面点了帮手栏上的一个：直播窗、字幕、思考链换成它的。"""
        with self._lock:
            if worker not in self._workers:
                return False
            prev = self._workers.get(self._focus or "")
            if prev is not None and prev.id != worker and prev.seen:  # 看过结果、离开了：并回主助手
                prev.merged = True
            target = self._workers[worker]
            if not (target.run and target.run.status in ACTIVE):  # 点进一个做完的：看过了
                target.seen = True
            self._focus = worker
            self.version += 1
        return True

    @property
    def supported(self) -> bool:
        return self._make is not None

    def state(self) -> dict | None:
        with self._lock:
            if not self._run:
                return None
            self._prune()
            d = self._run.snapshot()
            if self._prev and self._prev["id"] != d["id"]:
                d["prev"] = self._prev  # 上一句刚做完就接着做排队的下一句：页面靠这个把上一句收尾，不卡在「操作中」
            d["worker"] = self._w.id
            # 帮手栏按派出去的先后排，顺序不随你点哪个而变（正看着的只是高亮）；_busy 的排法是给分派用的
            order = list(self._workers.values())
            d["workers"] = [self._card(w) for w in order]  # 帮手栏：两个以上在干活时页面才显示
            return d

    def mark_card(self, card_id: str, **fields) -> None:
        """改一张结果卡片（「设置改了」点了撤销）：正在做的、做完留在聊天记录里的都改，刷新后还是这样。"""
        with self._lock:
            runs = [w.run.cards for w in self._workers.values() if w.run is not None]
            runs += [e["run"].get("cards") or [] for e in self._transcript if e.get("run")]
            for cards in runs:
                for c in cards:
                    if c.get("id") == card_id:
                        c.update(fields)
            self.version += 1

    def run_status(self, run_id: str) -> dict | None:
        """某一次任务现在怎样（status、result、note、error）：还在干的看帮手手上的，做完的看聊天记录；都没有是 None。"""
        with self._lock:
            for w in self._workers.values():
                if w.run is not None and w.run.id == run_id:
                    return {k: getattr(w.run, k) for k in ("status", "result", "note", "error")}
            for e in reversed(self._transcript):
                r = e.get("run")
                if r and r.get("id") == run_id:
                    return {k: r.get(k) for k in ("status", "result", "note", "error")}
        return None

    @property
    def persona(self) -> str:
        """最近一次页面带来的说话方式（定时任务替你开口时照用）。"""
        return self._persona

    @persona.setter
    def persona(self, value: str) -> None:
        self._persona = value

    def busy(self) -> bool:
        """手上有活（有帮手在干、有话排着队）。"""
        with self._lock:
            return bool(self._busy() or self._queued or self._video_queue)

    def transcript(self) -> list[dict]:
        """这次启动以来聊天窗里的记录，按先后：{"kind": "run", "run": 做完时的样子} / {"kind": "reach", "text": 它主动说的话}。
        正在做的那件不在里面（页面照常跟上它）。只在内存里，程序重启才清空：刷新、换页都还在，模型记得的最近几轮也一样。"""
        with self._lock:  # 还在干的帮手占好自己的位置：页面接上它时卡片放在这里，不排到最后
            live = [{"kind": "active", "id": w.run.id, "at": w.run.began} for w in self._busy()]
            return sorted([*self._transcript, *live], key=lambda e: e["at"])  # at / end：页面按它们排先后

    def _keep(self, entry: dict, at: float | None = None) -> None:
        """记一条进聊天记录。at：按你说话的先后排（一件事按开始的时候算，不按做完的时候），默认现在。"""
        with self._lock:
            entry = {**entry, "at": time.monotonic() if at is None else at}
            self._transcript = sorted([*self._transcript, entry], key=lambda e: e["at"])[-TRANSCRIPT:]

    def reach(self, why: str, persona: str = "") -> str | None:
        """它主动开口（页面定的时机：在线时间、你有一阵没说话）。手上有活、有话排着队就不说；
        说了就记进最近的对话（用户那一句是空的），你接着回它也听得懂。"""
        if self._reach is None:
            return None
        with self._lock:
            if self._busy() or self._queued or self._video_queue:
                return None
            history = tuple(self._history)
        text = self._reach(why, history, persona)
        if not text:
            return None
        with self._lock:
            if self._busy() or self._queued or self._video_queue:
                return None  # 它想的时候你发话了：不插嘴
            self._history = [*self._history, ("", text)][-HISTORY:]
        self._keep({"kind": "reach", "text": text})
        return text

    def frame(self) -> bytes | None:
        return self._frame

    def worker_state(self, worker: str) -> dict | None:
        """只看某一个帮手（它自己的直播场景用）：它这件事的进度；不带帮手栏。没有这个帮手返回 None。"""
        with self._lock:
            w = self._workers.get(worker)
            if w is None or w.run is None:
                return None
            d = w.run.snapshot()
            d["worker"], d["workers"] = w.id, []
            return d

    def worker_frame(self, worker: str) -> tuple[tuple[str, int], bytes | None]:
        """某一个帮手的最新画面和它的帧号。"""
        w = self._workers.get(worker)
        return ((worker, w.frame_version), w.frame) if w is not None else ((worker, -1), None)

    def _background(self, name: str, fn: Callable, *args) -> None:
        """记忆、经验这类后台整理：等手上没活、你一阵子没说话再问模型，免得你接着问的那句排在它后面。"""
        def go():
            give_up = time.monotonic() + 600
            while time.monotonic() < give_up:
                with self._lock:
                    busy = bool(self._busy())
                if not busy and time.monotonic() - self._said_at >= self._quiet:
                    break
                time.sleep(0.5)
            fn(*args)
        threading.Thread(target=go, daemon=True, name=name).start()

    def say(self, text: str, persona: str = "", flow: str = "") -> tuple[str, bool | str]:
        """用户说了一句话。没有帮手在干活：开始新任务。有帮手在问你问题：回的是选项就是回答，否则总管看是回答还是
        另一件事（拿不准、总管没接都当回答）。它还在想怎么回你上一句：排队。
        其余（有帮手在干活）都由总管看意图：闲聊、问常识自己直接回；说的是哪个帮手的事就交给它；要动手的另一件事
        另派一个帮手；拿不准就问你一句。
        返回（任务 id, True 交给了进行中的 / "queued" 排队 / "dispatched" 另派了帮手 / "stopped" 停了一个 /
        "answered" 总管直接回了 / "asked" 总管问你 / False 新开的）；回的、问的那句在 self.spoken。"""
        self._said_at = time.monotonic()
        self._persona = persona or self._persona
        text = self._with_asked(text)
        self.queued_as, self.queued_place = text, 0
        with self._lock:
            busy = self._busy()
        if not busy or self._plan is None or flow:
            return self.start(text, persona, flow), False
        waiting = [w for w in busy if w.run.status == "waiting"]
        asker = waiting[0] if waiting else None
        if asker is not None:  # 它问了你问题：多半是回答，但也可能是另一件事（总管看意图）
            if self._route is None or (asker.run.options and choice.pick(text, asker.run.options) is not None) or (
                    asker.run.questions and choice.answers_all(text, asker.run.questions)):
                return self._tell(asker, text), True  # 回的是选项（「2」「选二」）：一看就是回答，不用问模型
        else:
            if planner.only_input(text) and self._video_busy(busy):  # 视频帮手在忙、只发来链接 / 文件：排队，轮到时模型定
                return self._queue_video(text, persona)
            run = busy[0].run
            if len(busy) == 1 and not self._jobs_of(busy[0]) and not (run.steps or run.live or run.task):
                # 它只是在想怎么回你一句话（还不知道要动手）：你再说的是下一句，排队，回完这句接着回，不当成插话。
                with self._lock:
                    self._queued.append((text, persona))
                    self.version += 1
                return run.id, "queued"
        do, worker, picked = self._decide(text, busy, fallback=asker)
        if do == "dispatch" and (picked.kind == "video" or self._video_task(text)) and self._video_busy(busy):
            return self._queue_video(text, persona)  # 总管说是另一个视频的活：照样排队，不另派
        if do == "dispatch":
            return self._spawn(text, persona, kind=picked.kind, short=picked.short, title=picked.title), "dispatched"
        if do == "answer":
            answer = self._chat(text, tuple(self._history), self._persona) if self._chat else None
            if answer and not isinstance(answer, Hunch):
                return "", self._spoke(text, answer, "answered")
            # 总管判断这句和哪个帮手的事都无关，短路又说要动手（或者拿不准要去查）：是另一件事，另派帮手（塞给眼前的帮手会打断它）
            got = answer if isinstance(answer, Hunch) else Hunch("")
            return self._spawn(text, persona, hunch=got.text, intent=got.intent), "dispatched"
        if do == "ask":
            return "", self._spoke(text, picked.text, "asked", list(picked.options))
        if do == "stop":
            everyone = picked is not None and picked.all  # 总管看出要全停（「都别做了」）：每个帮手都停，排队的也不做了
            for w in (busy if everyone else [worker]):
                self._halt(w, text)
            if everyone:
                with self._lock:
                    self._video_queue.clear()
                    self._queued = []
            return worker.run.id, "stopped"
        return self._tell(worker, text), True

    def _halt(self, worker: Worker, text: str) -> None:
        """停掉这个帮手：先说一句「好，这就停」，气泡打完了再真停（立刻停的话，页面还没冒出这句，任务就结束了）。"""
        with self._lock:
            worker.run.told += 1
            worker.run.talk.append({"you": text, "at": len(worker.run.steps), "heard": True, "reply": STOP_REPLY,
                                    "answer": False, "settled": True})
            worker.stopping = True
            self.version += 1

        def halt() -> None:
            worker.cancel.set()
            for job in list(worker.jobs.values()):
                job.stop.set()

        timer = threading.Timer(len(STOP_REPLY) * STOP_TYPE + 0.2 + STOP_LAG, halt)
        timer.daemon = True
        timer.start()

    def _with_asked(self, text: str) -> str:
        """总管刚反问过你：回的是它给的做法之一（点的、回序号），就把你原来那句话带上（「海贼王是第几集？（另开一个帮手查）」），
        选项本身不是一件事。回的是别的话就照常处理（问过的话在最近的对话里，看得懂）。"""
        said, options = self._asked
        self._asked = ("", [])
        at = choice.pick(text, options) if said and options else None
        return text if at is None else f"{said}（{options[at]['title']}）"

    def _spoke(self, text: str, answer: str, kind: str, options: list[dict] | None = None) -> str:
        """总管自己回的一句（直接回答、或者问你交给谁）：进聊天记录和最近的对话，下一句接着看得懂。
        让你挑的几种做法（options，或者写在一句话里的「1）……2）……」）单独给页面画成一项一行。"""
        options = list(options or [])
        shown = answer
        if not options:
            shown, options = choice.options_in(answer)
        self.spoken, self.spoken_options = shown, options
        self.spoken_sticker = getattr(answer, "sticker", None)
        tip = str(getattr(answer, "suggest", "") or "").strip()
        self.spoken_suggest = ("" if not tip or tip in self._suggested or echoes(tip, [text, *self._recent_said()])
                               else tip)  # 猜你下一句：提过的、你已经说过的不再提
        self._suggested.add(tip)
        if kind == "asked" and options:
            self._asked = (text, options)
        with self._lock:
            history_text = answer if not options else shown + "\n" + "\n".join(
                f"{i}. {o['title']}" for i, o in enumerate(options, 1))
            self._history = [*self._history, (text, with_sticker(history_text, self.spoken_sticker))][-HISTORY:]
        self._keep({"kind": "chat", "you": text, "text": shown, **({"options": options} if options else {}),
                    **({"sticker": self.spoken_sticker} if self.spoken_sticker else {})})
        return kind

    def _decide(self, text: str, busy: list[Worker], fallback: Worker | None = None):
        """交给谁：问总管（模型）；没接、读不懂、出错就交给 fallback（在等你回答的那个：当回答），
        没有就交给排最前的那个帮手（和以前一样当插话）。"""
        if self._route is not None:
            with self._lock:
                roster = [{"id": w.id, "title": w.title or w.run.text, "progress": self._card(w)["progress"],
                           **({"asking": w.run.note} if w.run.status == "waiting" else {}),
                           **({"unnamed": True} if w.auto_short else {})} for w in busy]
                history = tuple(self._history)
            try:
                got = self._route(text, roster, history)
            except Exception:  # noqa: BLE001 —— 总管出错不能吞掉这句话：照旧交给眼前的帮手
                got = None
            if got is not None:
                self._rename(busy, got.names)
                if got.do in ("dispatch", "answer", "ask"):
                    return got.do, None, got
                worker = next((w for w in busy if w.id == got.worker), None)
                if worker is not None:
                    return got.do, worker, got
        return "steer", fallback or busy[0], None

    def _rename(self, busy: list[Worker], names: dict) -> None:
        """总管给简称是截原话的帮手起了名字（帮手栏出现时才用得上：两个以上帮手在干）：换上，以后不再改。"""
        with self._lock:
            for w in busy:
                name = str(names.get(w.id) or "").strip()[:SHORT_MAX]
                if w.auto_short and name:
                    w.short, w.auto_short = name, False
                    self.version += 1

    def _tell(self, worker: Worker, text: str) -> str:
        """交给这个帮手：干活时是插话，它问了问题时是回答。"""
        run = worker.run
        with self._lock:
            run.told += 1
            asked = run.status == "waiting"
            at = choice.pick(text, run.options) if asked and run.options else None
            # 只回了个序号（「1」「选二」）：聊天里写选的那一项，单看记录也看得懂；说了别的话就照原话
            self.answered_as = run.options[at]["title"] if at is not None and choice.by_number(text) else text
            run.talk.append({"you": text, "at": len(run.steps), "heard": False, "reply": "",
                             "when": round(time.monotonic() - run.began, 1),  # 过程记录：录像里哪一刻说的
                             "answer": asked,  # answer：回答它问的问题，照常进聊天框
                             "q": run.note if asked else "",  # 答的哪个问题：刷新、别处打开时照记录画「问题 → 你的回答」
                             "shown": self.answered_as})
            worker.last_activity = time.monotonic()
            self.version += 1
        worker.inbox.put(text)
        return run.id

    def _next(self, stopped: bool) -> None:
        """这一句做完了：排着队的、插了话却没来得及读的，合成一句一起交给它（一次回完，不一句一句排着回），
        一句都不丢。你点了停下就都不做了。"""
        leftover = []
        while True:
            try:
                said = self._inbox.get_nowait()
            except queue.Empty:
                break
            if said != HANDED_BACK:  # 交还的提示只给正在做的那件事：做完了才交还，不变成下一件事
                leftover.append((said, self._persona))
        with self._lock:
            pending = [] if stopped else [*leftover, *self._queued]
            self._queued = []
        if pending:
            text, persona = "\n".join(t for t, _ in pending), pending[-1][1]
            with self._lock:
                self._prev = self._run.snapshot() if self._run else None
            self._spawn(text, persona)  # 别的帮手还在干也不等：另开一个
        self._next_video()

    def start(self, text: str, persona: str = "", flow: str = "") -> str:
        with self._lock:
            if self._busy():
                raise LiveBusy
        return self._spawn(text, persona, flow)

    def _spawn(self, text: str, persona: str = "", flow: str = "", *, kind: str = "", short: str = "",
               title: str = "", hunch: str = "", intent: str = "") -> str:
        """新的一件事：派一个新帮手（不管别的帮手在不在干）。"""
        if self._make is None or self._library is None:
            raise LiveError("这台电脑上助手还不能动手", "现在只支持 Mac，Windows 版之后会加上。")
        kind = kind if kind in self._icons else "desktop"
        with self._lock:
            self._persona = persona or self._persona  # 没带（定时任务、聊天软件、接口）：沿用上次的，最初是存着的人格
            run = Run(uuid.uuid4().hex, text, flow=flow, hunch=hunch, intent=intent,
                      model=self.model_of() if callable(self.model_of) else {})
            self._worker_seq += 1
            worker = Worker(f"w{self._worker_seq}", kind=kind, short=(short or short_of(text))[:SHORT_MAX], title=title or text,
                            icon=self._icons.get(kind, ""), run=run, auto_short=not short)  # 光标重新游进来
            self._prune()
            if not self._busy():  # 别的帮手正在干：画面不换过来，帮手栏里多一格，用户点了才换
                self._focus = worker.id
                for old in self._workers.values():  # 都干完了、开始新的一件：上一批另派的（看没看过）都并回完整记录
                    old.merged = True
            else:
                worker.side = True
            self._workers[worker.id] = worker
            self.version += 1
        threading.Thread(target=self._bound(worker, self._work, run), daemon=True, name=f"live-{worker.id}").start()
        return run.id

    def cancel(self, worker: str = "") -> bool:
        """停下（「停下」按钮、急停）。worker 空 = 全都停。返回当时有没有任务在跑。"""
        with self._lock:
            busy = [w for w in self._busy() if not worker or w.id == worker]
            if not worker:  # 全都停：排着队的视频活也不做了
                self._video_queue.clear()
        for w in busy:
            w.cancel.set()
        return bool(busy)

    # ---------- 任务线程 ----------
    def _touch(self) -> None:
        with self._lock:
            self._w.last_activity = time.monotonic()
            self.version += 1

    def _end(self, run: Run, status: str, **fields: str) -> None:
        self._w.secrets.clear()  # 保密内容只在这件事里用：做完（停下、出错）就扔掉
        if run.clipboard is not None and self.clipboard is not None:  # 这件事动过剪贴板：用户原来的放回去
            with suppress(Exception):
                self.clipboard[1](run.clipboard)
            run.clipboard = None
        with self._lock:
            self._finish_step(run)
            run.status = status
            for k, v in fields.items():
                setattr(run, k, v)
            run.ended = time.monotonic()
            me = self._w
            me.ended_at = run.ended
            if self._focus == me.id:  # 正看着它做完：结果你看到了；不替你切走（等你自己点去别的窗口，它才并回去）
                me.seen = True
            self.version += 1
            picks, run.picks = run.picks, []
        for about, title, said in picks if self.chose is not None else ():  # 做完了才学偏好（记忆更新跟在回答后面）
            try:
                self.chose(about, title, said)
            except Exception:  # noqa: BLE001 —— 学不到偏好不影响这件事
                traceback.print_exc()
        said = [t["you"] for t in run.talk if not t.get("answer")]
        about = choice.situation_of(run.text) if not picks and said else ""
        if about and self.overruled is not None:  # 只发来链接、照偏好做了没问，你中途又改了：这个偏好作废，下次重新问
            try:
                self.overruled(about, "；".join(said))
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _check(self) -> None:
        if self._cancel.is_set():
            raise LiveCancelled

    def _begin(self, run: Run, name: str, think: str, action: str = "") -> Step:
        """开始新的一步：上一步记下用时，这一步排到链上。"""
        self._check()
        step = Step(name, think, action)
        with self._lock:
            self._finish_step(run)
            run.steps.append(step)
            run.marks = []  # 画面要动了：标注不追着跑，淡出
            self.version += 1
        self._step_began = time.monotonic()
        return step

    def _objective(self, run: Run, d) -> None:
        """模型给的目标、小清单：写到卡片上。第一次定不算「更新」，之后改了页面播「目标更新」。"""
        goal, parts, part_done = getattr(d, "goal", ""), getattr(d, "parts", ()), getattr(d, "part_done", None)
        if not (goal and goal != run.objective) and not parts and part_done is None:
            return
        with self._lock:
            if goal and goal != run.objective:
                run.objective = goal
                run.objective_n += 1
            if parts and not run.parts:
                run.parts = [{"text": t, "done": False} for t in parts]
            if part_done is not None and 1 <= part_done <= len(run.parts):
                run.parts[part_done - 1]["done"] = True
            self.version += 1

    def _strategy(self, run: Run, d, done: list) -> bool:
        """模型报的策略：和现在用的不一样就是换了一种（返回 True，卡片的「第 N 次尝试」也算一次，见 _Attempts）；
        换掉的那种记下最近的结果，之后每一步告诉模型，别绕回去原样再来。同一种反复失败不算换，归 _Stuck 管。"""
        name = getattr(d, "strategy", "")
        if not name or (run.strategies and library.loose(name) == library.loose(run.strategies[-1]["name"])):
            return False
        with self._lock:
            had = bool(run.strategies)
            if had and done:
                run.strategies[-1]["why"] = " ".join(str(done[-1]).split())[:WHY_MAX]
            run.strategies.append({"name": name, "why": ""})
            self.version += 1
        return had  # 第一次报的不算换

    def _speed(self, run: Run, state: str, tps: float | None) -> None:
        """模型的速度（engine.ports.llm.meter_on 报来的）：卡片最底下一行。pre = 读提示速度，tps = 出字速度，
        都留着上一次的；state = read（在读提示）/ out（在出字）/ idle（问完了）。"""
        speed = dict(run.speed)
        if state in ("read", "pre"):
            if tps is not None:
                speed["pre"] = tps
            if state == "read":
                speed["state"] = "read"
        else:
            speed["state"] = state
            if tps is not None:
                speed["tps"] = tps
        if speed != run.speed:
            with self._lock:
                run.speed = speed
                self.version += 1

    def _progress(self, run: Run, progress: dict | None) -> None:
        """工具报进度（卡片上的进度行）：变了才通知页面。"""
        if run.progress == progress:
            return
        with self._lock:
            run.progress = progress
            self.version += 1

    def _op(self, run: Run, kind: str, info: dict) -> None:
        """记一个真实操作（驱动每做一下就报一下）：直播页面和录像按它一下一声。
        按着挪（move）不出声，只带光标在画面上的位置（0–1）：光标跟着走，长按挪开了就换成拖动。"""
        if kind == "move":
            self._moved(run, float(info.get("x", 0.0)), float(info.get("y", 0.0)))
            return
        with self._lock:
            run.ops_n += 1
            run.ops.append({"n": run.ops_n, "kind": kind, "t": time.monotonic(),
                            **{k: v for k, v in info.items() if k in ("label", "text", "dy", "dx", "button")}})
            del run.ops[:-OPS_KEEP]
            self.version += 1

    def _moved(self, run: Run, x: float, y: float) -> None:
        screen = run.screen
        if not screen or not screen[2] or not screen[3]:
            return
        fx, fy = _on_screen(screen, x, y)
        now = time.monotonic()
        with self._lock:
            last = run.ops[-1] if run.ops else None
            run.ops_n += 1
            o = {"n": run.ops_n, "kind": "move", "t": now, "x": round(fx, 5), "y": round(fy, 5)}
            if last is not None and last["kind"] == "move" and now - last["t"] < MOVE_GAP:
                run.ops[-1] = {**o, "t": last["t"]}  # 挪得太密：只留最新的位置（换新编号，页面才知道又动了）
            else:
                run.ops.append(o)
                del run.ops[:-OPS_KEEP]
            self.version += 1

    def _wire(self, run: Run, driver) -> None:
        """让驱动的每个真实操作都记到这件事上（换了驱动、换了一件事都重新接）。"""
        if driver is not None and hasattr(driver, "on_op"):
            driver.on_op = lambda kind, info, run=run: self._op(run, kind, info)

    def _quietly(self, fn: Callable[[], None]) -> None:
        """标注线：停下（取消）就不再标，不把错误抛到别的线程里。"""
        with suppress(LiveCancelled, LiveError, self._cancel_error):
            fn()

    def _phase(self, run: Run, phase: str) -> None:
        """在等模型还是在动手：变了才通知页面。"""
        if run.phase != phase:
            with self._lock:
                run.phase = phase
                self.version += 1

    def _finish_step(self, run: Run) -> None:
        if run.steps and run.steps[-1].sec is None:
            run.steps[-1].sec = round(time.monotonic() - self._step_began, 1)

    def _warm(self, run: Run, held: dict) -> None:
        """要动手的事：模型想第一步的同时先把虚拟屏建好（建屏要一两秒），它一决定打开程序就能开，直播窗早点出来。
        只是聊天、问问题的不建（_HANDS 认不出要动手就不建）。"""
        if self._agent_tools is None or not _HANDS.search(run.text) or "display" in held:
            return

        def go():
            try:
                display, driver = self._agent_tools()
                held["display"] = display  # 收尾照样关掉：没用上也不会留着
                held["warm"] = (display, driver, display.start())
            except Exception:  # noqa: BLE001 —— 先建没建成，打开程序时照原样再建
                held.pop("warm", None)

        held["warming"] = threading.Thread(target=go, daemon=True, name="live-warm")
        held["warming"].start()

    def _tools(self, held: dict):
        """要开程序了：上一件事留下的虚拟显示器、先建好的就用它，没有再现建。"""
        if "display" in held and "target" in held:
            return held["display"], held["target"]
        if "warming" in held:
            held.pop("warming").join(WARM_WAIT)
        warm = held.pop("warm", None)
        if warm:
            held["warm_for"], held["warm_screen"] = warm[0], warm[2]
            return warm[0], warm[1]
        return self._agent_tools()

    def _show(self, run: Run, held: dict, stop: threading.Event, display: Display, target) -> Rect:
        """开虚拟屏、开始往页面送画面。先建好了、上一件事留下的就不再建。"""
        if held.get("display") is display and "screen" in held:  # 留着的屏：位置重新问（别的屏开关时系统可能挪了它）
            screen = held["screen"] = display.bounds() if hasattr(display, "bounds") else held["screen"]
        else:
            held.update(display=display, target=target)
            screen = held.pop("warm_screen", None) if held.get("warm_for") is display else None
            screen = held["screen"] = screen or display.start()
            held["owner"] = self._w
            held["pump"] = threading.Thread(target=self._pump, args=(display, stop, held), daemon=True, name="live-frames")
            held["pump"].start()
        with self._lock:
            run.live = True
            run.screen = screen
            self._w.driver = target
            self._w.shows = True  # 先做过后台任务（下载）、现在上屏动手了：画面又要送给它，不然直播窗一直空着
            self.version += 1
        self._record_task(run, display)  # 从头录：第一步「打开……」和它的字幕也在里面
        return screen

    def _work(self, run: Run) -> None:
        with self._lock:  # 用到才开的虚拟屏、程序、取画面的线程；上一件事留下的接着用
            held, self._kept = self._kept or {}, None
        held["owner"] = self._w  # 留着的屏：画面从现在起送给这个帮手
        self._w.driver = held.get("target")
        stop_frames = held.setdefault("stop", threading.Event())
        ending: dict = {"status": "done"}
        hang_up = cancel_on(self._cancel)  # 叫停了：正在等的模型回答马上断开，不等它把这一步想完
        hang_up.__enter__()
        metered = meter_on(lambda state, tps: self._speed(run, state, tps))  # 这件事里问模型的出字速度：卡片最底下一行
        metered.__enter__()
        try:
            parts = parse_sum(run.text)
            if run.flow and self._agent_tools is not None:  # 点名的流程：照存好的步骤做，不经过模型
                ending.update(self._named(run, held, stop_frames))
            elif self._plan is not None and self._agent_tools is not None:  # 做什么、开什么程序都由模型按这句话决定
                ending.update(self._agent(run, held, stop_frames))
            elif parts is None:
                raise LiveError("现在还没接模型，只会用计算器做算术", "试试：打开计算器算一下 1+1")
            else:
                step = self._begin(run, "查找现成流程", "先看看有没有能复用的流程")
                flow_id = self._library.find(FLOW_NAME)
                step.name = f"找到现成流程「{FLOW_NAME}」" if flow_id else "没有现成流程，要新建"
                self._touch()
                screen = self._show(run, held, stop_frames, *self._make())
                ending.update(self._reuse(run, screen, held["target"], flow_id, parts) if flow_id
                              else self._build(run, screen, held["target"], parts))
            if "display" in held:
                self._sleep(LINGER)
        except LiveCancelled:
            did = "、".join(s.name for s in run.steps[-5:] if not s.failed)
            ending = {"status": "stopped", "note": f"已停下。停之前做了：{did}" if did else "已停下，还没做什么。"}
        except LiveError as e:
            if self._cancel.is_set():  # 叫停时断开了模型请求：这是停下，不是出错
                did = "、".join(s.name for s in run.steps[-5:] if not s.failed)
                ending = {"status": "stopped", "note": f"已停下。停之前做了：{did}" if did else "已停下，还没做什么。"}
            else:
                ending = {"status": "failed", "error": str(e), "hint": e.hint}
        except Exception:  # noqa: BLE001 —— 后台线程，任何错误都要让页面知道，不能一直转圈
            traceback.print_exc()  # 意外的错：完整的报错打到运行 studio 的终端里，好查是哪一行
            ending = {"status": "failed", "error": "程序出了点意外，这件事没做完",  # 原始报错只在终端里，聊天框说人话
                      "hint": "再试一次；还不行就告诉开发者，详细的出错信息在运行工作室的终端窗口里。"}
        hang_up.__exit__(None, None, None)
        metered.__exit__(None, None, None)
        self._stop_jobs()  # 这件事结束：后台任务一律停掉，不留孤儿进程
        capture, run.capture = run.capture, None  # 这件事的录像：等最后的字幕打完再停（见下面 _tail）
        reason = None if ending["status"] == "done" else "停掉了"
        if capture is None:
            self._drop_scene(self._w)  # 它的直播场景：没在录就直接关
        with self._lock:
            slot_free = self._kept is None  # 几个帮手同时做完：只留一块（下一件事接着用），别的关掉
        if self.keep_display and "screen" in held and slot_free:  # 设置里要保留：虚拟显示器和上面的程序都留着，下一件事接着用
            ending["kept"] = True
            with suppress(Exception):  # 启动了却没接上窗口的程序留着没用：关掉（收尾出错不盖住结果）
                getattr(held.get("target"), "drop_strays", lambda: None)()
            with self._lock:
                self._kept = held
        elif capture is None:
            self._close(held)
        self._close_ask(run)
        self._last_was_task = run.task
        if self._w.secrets:  # 留下的记录（日志、对话记录、事后总结经验）只剩代号；给你的回答里密码写成圆点
            run.trace, run.retro, run.asks = self._seal(run.trace), self._seal(run.retro), self._seal(run.asks)
            ending = {k: self._reveal(self._seal(v)) if isinstance(v, str) else v for k, v in ending.items()}
        if ending.get("note"):  # 聊天气泡只显示纯文字：做完事的回答也去掉 **加粗** 这类标记
            ending["note"] = plain(ending["note"])
        answer = ending.get("note") or ending.get("error") or ("（这件事中途被停下了）" if ending["status"] == "stopped" else "")
        if capture is not None:  # 录到最后的字幕（做完了、回答）打完再停，场景和不留的屏也等录完再关
            close_after = None if ending.get("kept") else held
            shown = answer if ending["status"] != "failed" else "。".join(  # 和页面字幕打的一样：没做成 = 原因 + 怎么办
                x for x in (str(ending.get("error") or "").rstrip("。."), ending.get("hint")) if x)
            title = record_title(run.text, run.objective or self._w.title)  # 录像名：模型定的目标，没有就用开始时那个
            if self._w.secrets:
                title = self._seal(title)
            prompts = any(run.exchanges)
            trace = (run_trace.build(run, run.recorded, ending["status"], answer, prompts),
                     run.exchanges if prompts else [])
            threading.Thread(target=self._bound(self._w, self._tail, capture, reason, shown, close_after, title, trace),
                             daemon=True, name="record-tail").start()
        if self._record and run.asks:
            with suppress(Exception):  # 记不上不影响这件事本身
                self._record({"text": run.text, "status": ending["status"], "sec": round(time.monotonic() - run.began, 1),
                              "answer": answer, "asks": run.asks,
                              # 猜你下一句、问过的选择题（推荐的是哪项、你挑了哪项）：事后看猜得准不准
                              **({"suggest": run.suggest} if run.suggest else {}),
                              **({"choices": run.choices} if run.choices else {})})
        said = with_sticker(answer, ending.get("sticker")) + shown_cards(run.cards)
        self._history = [*self._history, (run.text, said)][-HISTORY:]
        if self._learn and ending["status"] == "done":
            self._background("live-learn", self._learn, run.said or [run.text])
        if self._lessons and ending["status"] in ("done", "failed") and worth_learning(run.trace):
            goal = "；".join(run.said or [run.text])
            self._background("live-lessons", self._lessons, goal, retro(run))
        stopped = ending["status"] == "stopped"
        self._emit("end", run_id=run.id, task=run.task, status=ending["status"], title=run.text, text=without_mark(answer),
                   seconds=round(time.monotonic() - run.began))
        if run.auto_show is not None:  # 找到很多处、模型没给用户看：自动放按出场分段的拼图
            with self._lock:
                run.cards.append(run.auto_show)
                run.auto_show = None
        self._end(run, ending.pop("status"), **ending)  # 收尾干净了才告诉页面结束
        # 按开始排；end = 做完的时候：页面重画时结果放在它真正结束的位置（几件同时干，先做完的排前面）
        self._keep({"kind": "run", "run": past(run.snapshot()), "end": run.ended or time.monotonic()}, at=run.began)
        self._next(stopped)

    def _close_ask(self, run: Run) -> None:
        """上一次问完模型以后动手用了多久、做了什么，补进那一条。"""
        if self._acting is None or not run.asks:
            return
        began, had, stepped = self._acting
        self._acting = None
        made = run.steps[stepped:]
        run.asks[-1].update(act=round(time.monotonic() - began, 1), did=[x[:200] for x in run.trace[had:]],
                            steps=[x.name for x in made], failed=any(x.failed for x in made))

    @staticmethod
    def _close(held: dict) -> None:
        """关掉虚拟显示器和这次自己开的程序（程序先放回原处）。"""
        for quiet in (lambda: "target" in held and held["target"].close(), lambda: "stop" in held and held["stop"].set(),
                      lambda: "pump" in held and held["pump"].join(1), lambda: "display" in held and held["display"].stop()):
            try:
                quiet()
            except Exception:  # noqa: BLE001, S110 —— 收尾出错不能盖住任务本身的结果
                pass

    def release(self) -> None:
        """不再保留了（设置关掉、工作室退出）：上一件事留下的虚拟显示器和程序现在就关。正在做的那件做完会照设置收尾。"""
        with self._lock:
            kept, self._kept = self._kept, None
        if kept:
            self._close(kept)

    def _agent(self, run: Run, held: dict, stop: threading.Event) -> dict:
        """模型一步一步决定，这里照做并把结果（含失败）告诉它：走一步看一步，错了它换办法。
        步数和重复次数的上限在这里，不靠模型自觉。"""
        done: list[str] = run.trace  # 同一份：收尾时整理经验
        viewed: dict[str, None] = {}  # 这件事里看过的字：翻走的也还记得
        before: set[str] = set()  # 上一步画面上的编号：这一步新出现的要标出来
        building, variables, driver, screen = None, {}, held.get("target"), held.get("screen")
        # 留着的屏：等第一次真要在屏上动手时才打开直播窗、开始录像（下载、视频分析这类后台活从头到尾不开，免得窗口闪一下）
        unshown = driver is not None and "display" in held and screen is not None
        self._warm(run, held)
        operations = tuple(self._library.operations())
        if (self._chat is not None and not run.hunch and not run.intent and not tasky(run.text, operations)
                and not goes_on(run.text, self._last_was_task)):  # 看着像闲聊、提问：先走短路
            answer = self._chat(run.text, tuple(self._history), self._persona)
            if isinstance(answer, Hunch):  # 要动手（拿不准的先把印象说出来）：切去干活，读懂的意思一起带过去
                with self._lock:
                    run.hunch, run.intent = answer.text, answer.intent
                    self.version += 1
            elif answer:
                done.append("直接回答（不用操作电脑）")
                self._suggest(run, getattr(answer, "suggest", ""))
                sticker = getattr(answer, "sticker", None)
                return {"note": str(answer), **({"sticker": sticker} if sticker else {})}
        if run.intent:
            done.append(f"聊天时读懂的意思：{run.intent}（当线索：对照用户原话和手头的东西，对得上就直接做，不再问一遍）")
        if run.hunch:
            done.append(f"已经先回了用户：「{run.hunch}」（还没查）。现在就去查，查清楚再回答，不要再问用户要不要查；"
                        "刚才说了印象、和查到的不一样就直说刚才记错了")
        with self._lock:  # 走到这里就是要认真做的事（一看就要动手，或者闲聊短路交回来了）：告诉页面
            run.task = True
            self.version += 1
        looked = False  # 「查流程」这一步：真要动手才显示，打个招呼不用
        rec = _Recording()  # 这次新建走过的每一步：存下来就是用户在应用页看到的流程
        stuck = _Stuck(effort.tries(self.grit))
        attempts = _Attempts()
        reread = _Reread()
        revisits = _Revisits()
        stale = _StaleNotes()
        cycles, last_way = CycleGuard(), ""  # 一步步做的动作也看打转：同一个动作做完画面来回变、又回到老样子
        steers: list[str] = []
        saved_flow, used_flow, checked, ready, description = "", "", False, driver is not None, ""  # 留着的程序：开着就能接着做
        acted = False  # 提醒过「还没操作过」
        files_waited = False  # 交差前等过在下的文件
        asked: list[str] = []
        totaled = False  # 核对过总数
        unfinished = False  # 核对过「画面上还写着没做完」
        nothing_done = False  # 核对过「动手的步骤一步都没成，画面上的结果可能是上次留下的」
        pointed = False  # 核对过「说在下面，却什么都没给」
        sourced = False  # 核对过出处
        doubted: set[str] = set()  # 提醒过「这个数没读到」的：再坚持就照做
        singles = 0  # 连着几次「问一次、做一下」
        thoughts: list[str] = []  # 前几步模型自己想的
        self._map = walking.Map()  # 只看得到眼前的画面时，程序替模型记地图

        def made_up(one: dict) -> bool:
            old = typed_stale(one, variables, run.text, steers)
            if old and old not in doubted:
                doubted.add(old)
                done.append(f"用户后来说了「{steers[-1]}」，要输入的「{old}」还是改之前的内容，这一步先没做。"
                            "按用户新说的输入；用了变量就在 type 里带 inputs 把它改掉")
                return True
            read = [run.text, *steers, *done, *viewed, *(x for p in self._history for x in p)]
            new = [n for n in typed_unseen(one, variables, read) if n not in doubted]
            if new:
                doubted.update(new)
                done.append(f"要输入的 {'、'.join(new)} 在这次读到的内容里没有，这一步先没做。"
                            "回到画面看清楚真实的内容再输入；还在加载就等一等（wait_for）")
            return bool(new)

        news = (0, 0)  # 上次有进展时：看过多少字、走过多少格
        fresh_at = 0
        for asked_times in range(AGENT_STEPS_MAX):
            self._check()
            now = (len(viewed), len(self._map.visited))
            if now[0] > news[0] or now[1] > news[1]:
                news, fresh_at = (max(now[0], news[0]), max(now[1], news[1])), asked_times
            if asked_times >= AGENT_STEPS and asked_times - fresh_at > PROGRESS_WITHIN and not self._running_jobs():
                break  # 问了很多次，最近又一直没有新东西：不是还在往前走，是在耗
            if self._quiet_job():  # 后台在跑、你没说话、也没有完成通知：程序自己等，不问模型「要不要等」（每次省一问）
                waited = self._wait_agent(run, None)
                if waited.startswith("等了"):  # 等满了还没做完：把进度告诉模型，它决定接着等还是怎样
                    done.append(waited)
            new_words = self._take_steers()
            steers += new_words
            done.extend(f"用户刚补充：{w}" for w in new_words)  # 中途纠正也是弯路：做完复盘时看得到在哪一步说的
            run.said = [run.text, *steers]
            self._close_ask(run)
            looking = time.monotonic()
            # 后台任务在跑（游戏）：画面归它，模型这时只等、回话、叫停，不给它看画面上的字（窗口里的局数、分数常是旧的）
            self._wire(run, driver)
            seen = tuple(driver.elements()) if driver and ready and not self._running_jobs() else ()
            if driver is not None and screen is not None and not unshown:
                self._window_box(run, driver, screen)
            remember_viewed(viewed, seen)
            self._note_downloads(run, done, seen, driver)
            if done and not done[-1].endswith("（画面没有变化）"):  # 画面没变是另一回事，_Stuck 管
                where = (self._map.pos, self._map.head) if self._map.on else None  # 迷宫：同样的走廊到处都是，要按位置分
                if back := revisits.after([t for _, t in seen], where):
                    done.append(back)
            if last_way and seen and (loop := cycles.note(last_way, repr(_Revisits.key([t for _, t in seen])),
                                                          run.steps[-1].name if run.steps else "")):
                done.append(f"提醒：在打转（{loop}）。别再这样做了，换一个明显不同的办法；画面上已经是要的结果就直接往下走")
            last_way = ""
            if attempts.acted and attempts.tool in SCREEN_ACTS and _mismatch(attempts.result(done)) \
                    and MISMATCH_NOTE not in done[-MISMATCH_GAP:]:  # 在画面上动了手却和预想不一样：先回头确认刚才认的东西
                done.append(MISMATCH_NOTE)
            if note := reread.review(seen):  # 题目那块变了：先重新审题（没变就照旧做）
                done.append(note)
            refs = {r for r, _ in seen}
            fresh = frozenset(refs - before) if before else frozenset()  # 第一眼全是新的，不用标
            before = refs
            if not self._running_jobs():  # 后台任务在跑：那一步还在做（页面照旧显示游戏），回插话的「思考中」在头像气泡上
                self._phase(run, "think")
            thinking = time.monotonic()
            jobs = self._job_situation(done)
            if run.final and not new_words and not self._running_jobs():
                # 后台的视频搜索已经把你问的答出来了：直接交差（卡片照常放），省一问（十几到几十秒）
                d, run.final = planner.Decision("", "finish", {"result": run.final}), ""
            else:
                d = self._plan_or_wait(run, building, variables, done, stale.mark(seen), operations, steers, driver, viewed,
                                       fresh, thoughts, new_words, jobs)
            decided = time.monotonic()
            run.asks.append({"at": round(decided - run.began, 1), "read": round(thinking - looking, 1),
                             "think": round(decided - thinking, 1), "gear": getattr(self._plan, "gear", ""),
                             "llm": getattr(self._plan, "stats", None) or {},
                             "tool": d.tool if d else "", "thought": (d.think if d else "")[:200]})
            run.exchanges.append(getattr(self._plan, "prompts", None) or [])
            with suppress(AttributeError):  # 用过就清：下一回没问模型（等后台任务）时不会把这一问的又记一遍
                self._plan.prompts = None
            self._acting = (decided, len(done), len(run.steps))
            self._check()
            run.retro += done[run.retro_at:]
            run.retro_at = len(done)
            if d is not None:
                run.retro.append(f"想：{d.think}" + (f"（回用户：{d.reply}）" if getattr(d, "reply", "") else ""))
            if new_words and d is not None:  # 模型想完了这几句插话：回了就给最后一句（页面冒在头顶），都标上有结果了
                with self._lock:
                    heard_now = [t for t in run.talk if t["heard"] and not t["answer"] and not t.get("settled")]
                    if heard_now and getattr(d, "reply", ""):
                        heard_now[-1]["reply"] = d.reply
                    for t in heard_now:
                        t["settled"] = True  # 页面等这个，不靠「在操作中」去猜：刚读到、还没开始想时也是操作中
                    self.version += 1
            self._phase(run, "act")
            if d is None:
                raise LiveError("模型没有给出能做的下一步", "换个说法再试一次。")
            self._objective(run, d)
            renamed = self._strategy(run, d, done)
            tries = attempts.step(d.tool, d.args, done, renamed)
            if d.tool in SCREEN_ACTS:
                last_way = _Attempts.way(d.tool, d.args)[:160]
            if tries != run.attempt:
                with self._lock:
                    run.attempt = tries
                    self.version += 1
            if redo := reread.hold(d):  # 题目变了还原样再做一遍：先不做，让它看清现在的题目
                done.append(redo)
                continue
            reread.acted(d, seen)
            self._await_marks(run)  # 模型想下一步的时候标注还在走：标完再动手、再交差
            a = d.args
            if d.tool == "open" and a.get("background") and not run.quiet:
                with self._lock:
                    run.quiet = True
                    self.version += 1
            advice = "" if d.tool in ("wait_agent", "job_kill") else stuck.after(d.tool, str(a), done[-1] if done else "")
            if getattr(d, "note", ""):  # 画面翻走就看不到了：记在这里，后面每一步都看得到
                done.append(f"记下：{d.note}")
            if advice == _Stuck.STOP:
                raise LiveError("试了很多次还是没有进展", "打开这个程序看看卡在哪，或者换个说法。")
            if advice:
                done.append(advice)
            if unshown and d.tool not in OFF_SCREEN:  # 第一次要在屏上动手：接着用留着的屏，重新问位置、开始录像
                unshown = False
                screen = self._show(run, held, stop, held["display"], driver)
            if not looked and d.tool in ("reuse_flow", "create_flow"):
                looked = True
                self._begin(run, f"找到能用的流程「{a.get('flow')}」" if d.tool == "reuse_flow" else "没有能用的流程，要新建",
                            "先看现有的流程，有能用的就不用重新操作")
            if d.tool == "show":  # 把找到的东西给用户看：拼图 / 列表 / 表格 / 大图，卡片接在回答后面（也算一步）
                self._begin(run, f"整理成{planner.SHOW_NAMES.get(str(a.get('kind')), '卡片')}", d.think)
                said = self._show_card(run, a)
                failed = "失败" in said
                if failed and run.steps:
                    run.steps[-1].failed = True
                done.append(said)
                answer = str(a.get("answer") or "").strip()
                if failed or not answer:
                    continue
                # 带了回答：给完就交差，不再单独问一次 finish
                d = planner.Decision(d.think, "finish", {"result": answer, "suggest": a.get("suggest") or ""})
                a = d.args
            if d.tool == "app_do" and str(a.get("answer") or "").strip():  # 改软件、顺手写好了回答：改成了就交差，省一问
                said = self._app_tool(run, d.tool, a, said=" ".join([run.text, *steers]))
                done.append(said)
                if " 失败：" in said or said.startswith("app_do 失败"):
                    continue
                d = planner.Decision(d.think, "finish", {"result": str(a["answer"]).strip(), "suggest": a.get("suggest") or ""})
                a = d.args
            if d.tool == "finish":
                if not files_waited and run.files is not None:  # 还有在下的：等下完再交差，结果有变就让它照新的说
                    files_waited = True
                    if changed := self._await_files(run):
                        done.append(changed)
                        continue
                marked = str(a.get("result", ""))  # 带出处编号的原样：核对出处、配引用原文用
                answer = cite.strip(marked)
                if building and ready and not rec.steps and not acted:  # 程序可能还留着上次的内容（计算器留着上次的结果）
                    acted = True
                    done.append("这次还没有操作过，画面上的内容可能是上次留下的，不算这次的结果。"
                                "用户要算、要查的要真的操作；只是让你打开程序就再 finish 一次")
                    continue
                tried = any(x.failed for x in run.steps) or any(x.startswith("回放流程") and "失败" in x for x in done)
                if run.task and tried and not any(x.hit for x in run.steps) and not nothing_done:
                    nothing_done = True  # 动手的每一步都没成，却要交差：画面上的结果多半是上次留下的
                    done.append("提醒：这件事里动手的每一步都没成功，你还什么都没做成。画面上看到的结果可能是上一次留下的，"
                                "不能当成这次的：自己动手做一遍，看到这次做出来的结果再交差；做不了就用 fail 照实说")
                    continue
                read = [run.text, *steers, *done, *(t for _, t in seen), *viewed, *(x for p in self._history for x in p)]
                left = left_on_screen(answer, [t for _, t in seen])
                if left and not unfinished:  # 要交差了，画面上还写着没做完：退回一次
                    unfinished = True
                    claimed = "你说做完了，可" if _DONE_CLAIM.search(answer) else ""
                    done.append(f"{claimed}画面上还写着「{left}」，说明还没做完。"
                                "用户要你做完就接着做，做不完就用 fail 照实说做到哪了；用户只是让你看一看，就照实回答再 finish")
                    continue
                attached = a.get("attach") == "found" and run.found  # 找到的原文由程序接在回答后面
                if not pointed and not run.cards and not attached and gives_nothing(answer):  # 说「都在下面」，可什么都没给
                    pointed = True
                    done.append("回答里说东西在上面 / 下面，可这件事里还没给用户看任何东西（用户只看得到你的回答和卡片，"
                                "看不到工具交给你的内容）。一条条的、分组的、东西多的用 show 给他看"
                                "（抓到的清单用 list + links），只有几句话就直接写进回答")
                    continue
                unseen = unseen_numbers(answer, read)
                if unseen:  # 分析过的视频的名字和总结也给模型看过（视频清单）：从那里答的数不算编的
                    unseen = unseen_numbers(answer, [*read, *self._video_facts()])
                if unseen and not checked:  # 交出之前核对一次：数字要是真读到的
                    checked = True
                    done.append(f"回答里的 {'、'.join(unseen)} 在这次读到的内容里没有。再看一眼；还确认不了就照实说确认不了")
                    continue
                why = cite.problem(marked, run.sources)
                if why and not sourced:  # 查过网的回答：说法要标出处，标的来源里要真有（退回一次）
                    sourced = True
                    done.append(why)
                    continue
                counted = [int(m) for x in done for m in _COUNTED.findall(x)]
                said = [int(m) for m in _TOTAL.findall(answer)]
                if counted and said and not totaled and any(abs(n - max(counted)) > max(3, max(counted) // 5) for n in said):
                    totaled = True  # 总数要照读到的数：差得多就再核对一次
                    done.append(f"回答里说一共 {'、'.join(map(str, said))}，读全部时一共读到 {max(counted)} 段。"
                                "总数要照真读到的数；数不准就别说总数，只说找到的那几条")
                    continue
                if a.get("attach") == "found" and run.found:  # 找到的原文由程序附上：不让模型一个字一个字抄（又慢又可能抄错）
                    answer = f"{answer.rstrip()}\n\n" + "\n".join(run.found)
                goal = "；".join([run.text, *steers])  # 用户中途改了主意，按改过的算
                building_done = building and rec.steps and not rec.mixed and not rec.unreplayable and not just_moves(rec.steps)
                outcome = self._judge(goal, answer) if self._judge and (building_done or saved_flow) else "done"
                if outcome not in ("done", "unknown"):  # 只从办成的里学
                    if saved_flow:
                        self._library.discard(saved_flow)
                    saved_flow, building_done = "", False
                if building_done:  # 省一次问模型：做完了直接存
                    kept = self._worth_keeping(run, rec, variables, goal, done)
                    try:
                        if kept:
                            saved_flow = self._library.save_built(
                                building, rec.app, rec.geo, rec.reference, rec.anchor(driver), kept,
                                variables=tuple(v for v in variables if _uses(kept, v)), description=description)
                    except (LiveError, ValueError, OSError):
                        saved_flow = ""  # 没存上不影响回答
                if run.cards:
                    answer = drop_pointers(answer)
                self._suggest(run, str(a.get("suggest") or ""))
                with self._lock:
                    run.cites = cite.cites(marked, run.sources)
                return {"result": answer, "note": answer or "做完了。", "flow_id": saved_flow or used_flow}
            if d.tool == "fail":
                raise LiveError(str(a.get("reason", "做不了")))
            if d.tool == "ask_user":
                question = str(a.get("question", "")) or "需要你说清楚一点。"
                options = list(a.get("options") or [])
                questions = list(a.get("questions") or [])
                if not options and not questions:  # 选项写在一句话里（「1）……2）……」）：拆开，页面一项一行
                    question, options = choice.options_in(question)
                if question in asked or len(asked) >= MAX_QUESTIONS:  # 问过了还问：不再追着问，这件事到这里
                    return {"note": f"这件事先放下了，还差：{question}"}
                asked.append(question)
                reply = self._wait_answer(run, question, options, questions)
                if reply is None:  # 等太久没等到：问题已经在聊天里了，收尾不再照抄一遍
                    return {"note": NO_ANSWER_NOTE}
                if questions:
                    reply = self._picked_many(run, question, questions, reply,
                                              choice.situation_of(run.text) or str(a.get("about") or ""))
                elif options:  # 程序认得出的情况（只发来链接 / 文件）用程序的固定名字记，模型每次的说法都不一样
                    reply = self._picked(run, question, options, reply,
                                         choice.situation_of(run.text) or str(a.get("about") or ""))
                steers.append(reply)
                done.append(f"问了用户「{question}」，用户回答：{reply}")
                continue
            if d.tool == "to_review":
                to, text = str(a.get("to", "")), str(a.get("text", ""))
                if not self._review:
                    return {"note": f"拟好了，发给 {to}：{text}（这里没有审核，这次不会发）"}
                opened = [x[3:] for x in done if x.startswith("打开 ") and "失败" not in x]
                item_id = self._review(app=opened[-1] if opened else "", to=to, draft=text,
                                       said=str(a.get("said", "")), why=str(a.get("why", "")), flow=str(a.get("flow", "")))
                return {"note": f"拟好了，放进了审核（第 {item_id} 条）：发给 {to}「{text}」。你在审核页点了才会发"}
            if d.tool == "reuse_flow":
                name, inputs = str(a.get("flow", "")), a.get("inputs") or {}
                filled = "，".join(f"{k}={v}" for k, v in inputs.items())
                step = self._begin(run, f"用现有流程「{name}」" + (f"（{filled}）" if filled else ""), d.think)
                backstage = self._library.backstage(name)
                if backstage:  # 助手自己建的：在虚拟屏里回放，不动你的鼠标键盘
                    flow_used, app = backstage
                    if driver is None:
                        display, driver = self._tools(held)
                        screen = self._show(run, held, stop, display, driver)
                    try:
                        self._claim(app, driver)
                        driver.open(self._fill(app, inputs))  # 网页流程的起始网址可以带变量（搜索结果页 ?wd={关键词}）
                        place(driver, screen)
                        ready = True
                        with self._lock:
                            self._w.programs.add(app)
                        status, detail = self._replay_backstage(run, screen, driver, flow_used, app, inputs, name)
                    except LiveError as e:
                        status, detail = "failed", str(e)
                    self._library.note_replay(flow_used, status in ("ok", "held", "ended"))
                    used_flow = flow_used if status in ("ok", "held") else used_flow
                else:
                    status, detail = self._library.run_flow(name, inputs, self._cancel)
                if status == "cancelled":
                    raise LiveCancelled
                if status == "held":
                    done.append(f"回放流程「{name}」走到发送前停下了，还没发。先看当前画面：发给的对象、要发的内容都是用户说的，"
                                "再自己按发送；对象不对就别发，从当前画面改到对的地方再发")
                    continue
                if status != "ok":
                    step.failed, step.think = True, detail
                    self._touch()
                    done.append(f"回放流程「{name}」到一半失败：{detail}。程序还开着，看当前画面接着做")
                    continue
                done.append(f"{replay_note(name, inputs)}：做完了" + (f"，读到：\n{planner.as_data(detail)}" if detail else ""))
                continue
            if d.tool == "create_flow":
                building, variables = str(a.get("name", "")), {k: str(v) for k, v in (a.get("inputs") or {}).items()}
                description = str(a.get("description", ""))
                self._begin(run, f"新建流程「{building}」", d.think)
                done.append(f"新建流程「{building}」")
                app = str(a.get("app", ""))
                if app and "://" not in app and driver is None:  # 省一次问模型：要操作哪个程序已经说了
                    driver, screen, ready = self._open_program(run, app, f"先打开{app}", done, held, stop, driver, screen, ready)
                continue
            if d.tool == "save_flow":
                step = self._begin(run, f"保存流程「{building}」", d.think)
                if not rec.steps or rec.mixed or rec.unreplayable:  # 只是打开一下、跨了程序、要当场看画面：没有能存的，不算失败
                    step.name = ("这次操作了不止一个程序，不存流程" if rec.mixed else
                                 "这次有回放不了的动作（当场看画面、描线），不存流程" if rec.unreplayable
                                 else "这次只打开了程序，不用存流程")
                    self._touch()
                    done.append("没有存流程（不要说已保存）")
                    building = None
                    continue
                kept = self._worth_keeping(run, rec, variables, "；".join([run.text, *steers]), done)
                if not kept:
                    done.append("这次的步骤下次用不上，没有存流程（不要说已保存）")
                    building = None
                    continue
                try:
                    saved_flow = self._library.save_built(
                        building, rec.app, rec.geo, rec.reference, rec.anchor(driver), kept,
                        variables=tuple(v for v in variables if _uses(kept, v)), description=description)
                    done.append(f"保存流程「{building}」：存好了，用户在应用页能看到")
                except (LiveError, ValueError, OSError) as e:
                    step.failed, step.think = True, str(e)
                    self._touch()
                    done.append(f"保存流程「{building}」失败：{e}")
                building = None
                continue
            if d.tool == "open":
                target = str(a.get("target", ""))
                if "://" in target:  # 网址里写了 {搜索词} 这样的变量：填上这次的内容再开，不然搜的是这几个字本身
                    target = self._fill(target, variables)
                driver, screen, ready = self._open_program(run, target, d.think, done, held, stop, driver, screen, ready)
                if "://" in target and ready and "失败" not in done[-1]:
                    acted = True  # 打开网址就是这次做的事：画面上的搜索结果不是上次留下的
                continue
            if d.tool in ("app_query", "app_do"):
                done.append(self._app_tool(run, d.tool, a, said=" ".join([run.text, *steers])))
                continue
            if d.tool in ("web_search", "web_fetch", "web_list"):
                done.append(self._web_tool(run, d.tool, a, d.think, stop))
                continue
            if d.tool in ("read_clipboard", "write_clipboard"):
                done.append(self._clipboard(run, d))
                continue
            if d.tool == "download_file":
                done.append(self._download_file(run, d, driver))
                continue
            if d.tool == "calc":
                try:
                    got = kit.calc(str(a.get("expr", "")), a.get("numbers"), str(a.get("op") or "sum"))
                    done.append(f"算：{a.get('expr') or a.get('op')} = {got}")
                except (ValueError, KeyError, SyntaxError, ZeroDivisionError, TypeError) as e:
                    done.append(f"算 失败：{e}")
                continue
            if d.tool == "wait_agent":
                done.append(self._wait_agent(run, a.get("timeout_ms")))
                continue
            if d.tool == "job_kill":
                done.append(self._job_kill(str(a.get("job", ""))))
                continue
            if d.tool in ("video_brief", "video_edit", "video_download", "video_find"):  # 不用窗口：视频帮手在后台做
                start = {"video_brief": self._start_video, "video_edit": self._start_edit, "video_download": self._start_fetch,
                         "video_find": self._start_find}
                done.append(start[d.tool](run, d))
                acted = True
                continue
            if driver is None or not ready:  # 没打开成功就没有窗口可操作
                done.append(f"{d.tool} 失败：还没有打开任何程序。上一个打不开就换一个，或者用 fail 说明")
                continue
            if d.tool == "play_game":
                done.append(self._start_game(run, d, driver, held.get("display")))
                acted = True
                continue
            if d.tool in ("grid", "route", "read_all", "wait_for", "walk"):
                done.append(self._kit(run, d, driver, viewed, rec if building else None))
                acted = True  # 真读过、走过了：画面上的不是上次留下的
                continue
            if d.tool == "zoom":
                done.append(self._zoom(run, d, driver))
                continue
            if d.tool in ("click_look", "drag_look") and rec is not None:
                rec.unreplayable = True
            if d.tool == "click_look":
                looks = [str(x) for x in a.get("looks") or [] if str(x).strip()] or [str(a.get("look") or "")]
                areas = {}  # 依次点几样：多半在同一块里，那一块只找一次
                rest = {k: v for k, v in a.items() if k not in ("look", "looks")}
                for i, look in enumerate(looks):
                    if i and not self._inbox.empty():  # 点到一半你说话了：先听你的
                        done.append(HOLD_NOTE)
                        break
                    done.append(self._click_look(run, _Sub("click_look", {**rest, "look": look}, d.think), driver, screen,
                                                 areas if len(looks) > 1 else None))
                    if "没找到这样的东西" in done[-1] or "失败" in done[-1]:
                        break
                continue
            if d.tool == "drag_look":
                done.append(self._drag_look(run, d, driver, screen))
                continue
            if d.tool == "find":
                text, pattern = str(a.get("text", "")), str(a.get("pattern", ""))
                extra = {k: a[k] for k in ("pattern", "role", "exact", "within") if a.get(k)}
                what = text or pattern or f"所有 {a.get('role')}"
                self._begin(run, f"找「{what}」", d.think)
                try:
                    found = driver.find(text, **extra) if extra else driver.find(text)
                except (re.error, LiveError) as e:
                    done.append(f"找「{what}」失败：{e}")
                    continue
                items = getattr(driver, "found_items", None)
                pairs = items() if items is not None else [("", t) for t in getattr(driver, "found", lambda: [])()]
                run.found = [t for _, t in pairs]
                acted = True  # 读过整个窗口：画面上的是这次看到的，不是上次留下的
                self._progress(run, card_progress(f"找「{what[:12]}」", side=f"找到 {found} 处"))
                self._callouts(run, [{"ref": r, "n": i, "note": " ".join(t.split())[:24]}
                                     for i, (r, t) in enumerate(pairs, 1) if r], driver, screen)
                if found and (extra or found > FIND_INLINE):  # 一批：每一处带编号原样交给它（按页面顺序），不用再滚着读
                    shown = [f"{r} {t}".strip() for r, t in pairs[:FIND_SHOW]]
                    more = f"（只列了前 {FIND_SHOW} 处）" if len(pairs) > FIND_SHOW else ""
                    done.append(f"找「{what}」：整页找到 {found} 处，按页面顺序{more}（前面是编号，可以直接点）：\n"
                                + planner.as_data("\n".join(shown))
                                + f"\n{ATTACH_HINT}")
                else:
                    done.append(f"找「{what}」：找到 {found} 项，排在当前画面最前面" if found
                                else f"找「{what}」：整页都没有，可能不在这个窗口、或写法不一样")
                continue
            if d.tool == "extract":
                done.append(self._extract(run, d, driver, screen))
                acted = True
                continue
            if d.tool == "steps":  # 一次决定好几步，中间不再问模型：错了就停，把情况交回去
                planned, areas = dict(seen), {}
                batch = a.get("list") or []  # 不限步数：失败、点了没反应、用户插话、急停都会停下
                for i, one in enumerate(batch):
                    if _submits(one, planned) and not self._inbox.empty():
                        done.append(HOLD_NOTE)
                        break
                    if made_up(one):
                        break
                    if len(batch) >= REPEAT_PROGRESS:
                        self._progress(run, card_progress(f"第 {i + 1} / {len(batch)} 步", done=i, total=len(batch)))
                    sub = _Sub(str(one.get("tool", "")), one.get("args") or {}, d.think,
                               i + 1 < len(batch) and _plain_key(one) and _plain_key(batch[i + 1]))
                    if sub.tool == "click_look":  # 按看到的点也能连着做（「依次点击：足球、甜甜圈、蝴蝶」）
                        if rec is not None:
                            rec.unreplayable = True
                        done.append(self._click_look(run, sub, driver, screen, areas))
                    else:
                        self._act(run, sub, driver, screen, variables, done, planned, rec if building else None)
                    if "没找到这样的东西" in done[-1]:
                        break
                    if (done[-1].endswith(("（画面没有变化）", f"（{BLIND}）")) and sub.tool == "click") or "失败" in done[-1]:
                        break
                continue
            if made_up({"tool": d.tool, "args": a}):
                continue
            if d.think and d.tool not in ("finish", "fail"):
                thoughts.append(d.think[:THOUGHT_CHARS])
            singles = singles + 1 if d.tool in ("press_key", "click") else 0
            if singles == SINGLE_PRESSES:  # 只提醒一次：探路时一下一下按也是正常的
                done.append(BATCH_HINT)
            if _submits({"tool": d.tool, "args": a}, dict(seen)) and not self._inbox.empty():
                done.append(HOLD_NOTE)  # 发出去之前用户又说话了：先听他说，可能是要改内容
                continue
            self._act(run, d, driver, screen, variables, done, dict(seen), rec if building else None)
        raise LiveError(f"走了 {asked_times} 步还没做完", "这件事可能太复杂，拆小一点再试。")

    def _claim(self, target: str, driver) -> None:
        """要开这个程序了（模型说开、回放流程开都一样）：别的帮手正在用就不开；别的帮手、留着的屏上开着却没在用的，
        叫它放手，这边自己开（不然会被当成「你自己开着的程序」，不敢碰）。开成了记到这个帮手名下。"""
        with self._lock:
            owner = next((w for w in self._busy() if w is not self._w and _same_program(target, w.programs)), None)
        if owner is not None:  # 两个帮手不同时操作一个程序
            raise LiveError(f"「{target}」{owner.short or '另一个帮手'}正在用，等它做完再开")
        self._take_over(target, driver)

    def _take_over(self, target: str, driver) -> None:
        """别的帮手（或留着的虚拟屏）开着这个程序却没在用：叫它关掉，这边自己开。正在用的上面已经拦下了。"""
        with self._lock:
            others = [w.driver for w in self._workers.values() if w is not self._w and w.driver is not None]
            kept = (self._kept or {}).get("target")
        for d in {id(x): x for x in [*others, kept] if x is not None and x is not driver}.values():
            if getattr(d, "holds", lambda _t: False)(target):
                with suppress(Exception):  # 关不掉就让这边照常去开，开不了会说清楚
                    d.give_up(target)

    def _take_steers(self) -> list[str]:
        got = []
        while True:
            try:
                got.append(self._inbox.get_nowait())
            except queue.Empty:
                break
        if got:
            self._heard(len(got))
        return got

    def _heard(self, n: int) -> None:
        """插的话交给模型了：页面这时才说「已收到」。"""
        with self._lock:
            if self._run:
                self._run.heard += n
                for t in [t for t in self._run.talk if not t["heard"]][:n]:
                    t["heard"] = True
                self.version += 1

    def _picked(self, run: Run, question: str, options: list[dict], reply: str, about: str) -> str:
        """选择题的回答：对上第几项（序号、名字、点的按钮）就记下，交给 chose 学偏好；交给模型的话带上选的是哪项。"""
        got = choice.pick(reply, options)
        with self._lock:
            run.choices.append({"question": question, "options": options, "picked": got})
            self.version += 1
        if got is None:
            return reply
        title = options[got]["title"]
        if any(o.get("danger") for o in options):  # 删东西前的确认：每次都要你亲口定，不学成习惯
            return reply if choice.same(reply, title) else f"{reply}（选的是：{title}）"
        with self._lock:
            run.picks.append((about, title, reply))  # 先记着：事情做完再学偏好、写记忆、告诉你，不插在干活中间
        return reply if choice.same(reply, title) else f"{reply}（选的是：{title}）"

    def _picked_many(self, run: Run, question: str, questions: list[dict], reply: str, about: str) -> str:
        """几道题一起问的回答：每道题对上第几项就分开记（每道题各学各的偏好）；交给模型的话写清每道题选了什么。"""
        picks = choice.pick_many(reply, questions)
        with self._lock:
            run.choices.append({"question": question, "questions": questions, "picked": picks})
            for q, k, on in zip(questions, picks, choice.active(questions, picks), strict=True):
                if on and k is not None:
                    run.picks.append((choice.question_key(about, q["header"]), q["options"][k]["title"], reply))
            self.version += 1
        got = choice.answer_text(questions, picks)
        return got or reply  # 对上了就只给按题写好的这一份：原话（「下载视频 · 只下载」）是同样几项，再带上就说了两遍

    def remembered(self, changes: list[dict]) -> None:
        """记忆里记下、改了、忘了什么：聊天里告诉你（记进聊天记录，刷新也在），页面马上收到。"""
        lines = [c for c in changes if c.get("content")]
        if not lines:
            return
        self._keep({"kind": "memo", "changes": lines})
        if self.on_memo is not None:
            self.on_memo(lines)

    def _wait_answer(self, run: Run, question: str, options: list[dict] | None = None,
                     questions: list[dict] | None = None) -> str | None:
        """问了用户：任务不结束，等他回答。等太久就算了（返回 None）。
        它还在想的时候你已经又说了一句（排着队的）：那就是回答，不让你对着问题干等到超时。"""
        with self._lock:
            early, self._queued = self._queued, []
            if early:
                for text, _ in early:
                    run.told += 1
                    run.heard += 1
                    run.talk.append({"you": text, "at": len(run.steps), "heard": True, "reply": "", "answer": True,
                                     "q": question})
                self.version += 1
                return "\n".join(text for text, _ in early)
            run.status, run.note = "waiting", question  # 画面不换过来：页面用橙点和气泡提醒，用户点了才换
            run.options, run.questions = list(options or []), list(questions or [])
            self.version += 1
        self._emit("ask", run_id=run.id, title=run.text, text=question, options=list(options or []),
                   questions=list(questions or []))
        deadline = time.monotonic() + ANSWER_WAIT
        reply = None
        while reply is None and time.monotonic() < deadline:
            self._check()
            try:
                reply = self._inbox.get(timeout=0.2)
            except queue.Empty:
                continue
        with self._lock:
            run.status, run.note, run.options, run.questions = "running", "", [], []
            if reply is not None:
                run.heard += 1
                for t in [t for t in run.talk if not t["heard"]][:1]:
                    t["heard"] = True
            self.version += 1
        return reply


