"""read_all 读控件的那条路：边滚边读一长串内容（评论区、聊天记录、帖子、动态、朋友圈），各平台通用。

每一屏：读看得见的控件 → 同一条的字连成一条 → 和已读的按重合接上 → 这一屏的「接着看」控件一起点完
（展开全文总点；N 条回复按回复多少；加载更多 / 下一页接着点；登录墙、到底了就停）→ 按量好的距离滚一屏。
停在哪由参数定：读够 limit 条、到 seconds 秒、读到 to / since 的标记、到底、要登录；each 都照实说。
每下滚多远是闭环的：按看得见高度的 READ_SHARE 滚，滚完用两屏都在的控件量实际走了多少，下一下按比例修正。
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext, suppress
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import numpy as np

from cyber_worker.automation.act.gestures import STROKE_MAX
from cyber_worker.automation.agent import feed_table, page_turn, ranked_rows, screen_cards
from cyber_worker.automation.agent.base import Driver, LiveError
from cyber_worker.automation.agent.clock_jump import TreeSight, seek
from cyber_worker.automation.agent.clock_span import ClockSpan, many_clocks
from cyber_worker.automation.agent.common import CLIPPED, remember_viewed
from cyber_worker.automation.agent.continuation import (
    END,
    FULL_TEXT,
    MORE,
    REPLIES,
    WALL,
    clickable_words,
    compile_words,
    count_of,
    kind_of,
    leaves,
)
from cyber_worker.automation.agent.feed_record import (
    SEP,
    dated_only,
    distinct,
    inside_list,
    is_item,
    plain_meta,
    record_of,
    same_list_edges,
    split_merged,
    with_facts,
)
from cyber_worker.automation.agent.feed_record import dated as is_dated
from cyber_worker.automation.agent.list_end import ListEnd, unchanged
from cyber_worker.automation.agent.page_left import LEFT, NO_FOLDS, come_back, replaced
from cyber_worker.automation.agent.scroll_index import normalize
from cyber_worker.automation.agent.state import Run, marker, said
from cyber_worker.automation.agent.timebound import (
    as_asked,
    cutoff_of,
    day_notes,
    day_range,
    end_marker,
    is_label,
    label_order,
    time_of,
    undecided,
)
from cyber_worker.automation.agent.tools import api_list, api_pics, console, title_list
from cyber_worker.automation.agent.tools.places import ScreenPlaces, program_of, view_of, window_of
from cyber_worker.automation.agent.tools.pulse import steady
from cyber_worker.automation.agent.tools.read import (
    COUNT_NOTE,
    END_MARK,
    READ_ALL_MAX,
    between,
    blind,
    both_ends,
    card_progress,
    from_picture,
    keep_in_order,
    range_report,
    read_progress,
)
from cyber_worker.automation.netcap import sites
from cyber_worker.automation.pagemodel import align
from cyber_worker.engine import row_facts
from cyber_worker.engine.ranking import SETTLED

READ_SECONDS = 600.0  # 没说读多久：最多读这么久（秒），先交出读到的
FIRST_LEG = 90.0  # 没说读到哪为止的：先读这么久就交回去，够不够、要不要接着读由模型看
SECONDS_MAX = 1800.0
REPLY_CAP = 20  # 没说楼中楼看不看：回复不超过这么多条的楼才点开（几百条的楼点开要读很久）
ALL_REPLIES = 10**9
FOLDS_PER_SCREEN = 12  # 一屏最多连着点这么多个「展开」，再统一等一次
READ_SHARE = 0.85  # 每下滚看得见高度的这么多：留一截重叠，两屏才接得上
READ_SETTLE = 1.2  # 点完、滚完最多再等这么久画面出来（驱动自己已经等到变化了）
SETTLE_STEP = 0.1
STILL_MOVE = 2.0  # 一下滚动量出来不到这么多点：没滚动
MANY = 150  # 读到这么多条以上：提示要归纳用 extract
SORT_EXTRA = 4  # 排序按钮的字最多比要的多这么几个（「最新」→「按最新」）
SINGLE_KEY = 6  # 两屏只共有一条时，这条（去掉会变的）至少这么多字才算认得准
TIME_PART = 16  # 一条里这么短的一段写的是时间（「2小时前」「12-10 18:20」）：拼接时不比
SHARE_MIN = 0.5  # 接不上一次，以后每下少滚一点（多留重叠），最少滚看得见高度的这么多
SHARE_CUT = 0.8
LOAD_READ = 4.0  # 滚完网页还在加载：最多再等这么久再读


LOADING_LINE = re.compile(r"^(正在加载|加载中|loading)", re.I)


READ_BLOCK = ("。认出了 {n} 条（名字、时间、正文、回复谁都对好了，按顺序编号 1–{n}）：要把它们列给用户看，"
              "用 show 的 blocks 放一块 {{\"type\": \"read\"}}（只要其中几条加 from / to），程序原样填进卡片，"
              "不要自己一条条抄；回答里只说你的归纳")


def screen_lines(texts: list[str], words: dict) -> list[str]:
    """一屏的内容（同一条连成一行）：去掉每条里的「展开」「N 条回复」这类控件（点开前后它们会变，拼接时对不上），
    整条都是控件、加载提示的不要。"""
    holders = {p.strip()[m.end():].strip() for t in texts for p in t.split(SEP) if (m := INPUT.match(p.strip()))}
    out = []
    for text in texts:
        for seg in _between_inputs(text, holders):
            parts = [p for p in seg if kind_of(p, words) is None]
            while parts and plain_meta(parts[0]):  # 开头的赞数、「回复」是上一条的尾巴
                parts.pop(0)
            line = SEP.join(parts)
            if line and not LOADING_LINE.search(line):
                out.extend(split_merged(line))
    return out


INPUT = re.compile(r"^输入框(?:（[^：]*）)?：")  # 输入框读出来是这样开头（ax 的角色名，后面可能带选没选中、叫什么）


def _between_inputs(text: str, holders: set[str]) -> list[list[str]]:
    """一条里夹着输入框（回复框、评论框）：输入框和它的提示字不是内容；网页没给每条外框时，输入框两边是两条，从那里切开。
    后面接着链接卡片（标题 + 同样标题的封面）的，卡片也另算（没有发布时间，交出去前会去掉）。"""
    segs: list[list[str]] = [[]]
    for p in (x.strip() for x in text.split(SEP)):
        if INPUT.match(p):
            segs.append([])
        elif (m := CARD_PIC.match(p)) and segs[-1] and segs[-1][-1] == m.group(1).strip():
            segs.append([segs[-1].pop(), p])  # 链接卡片（推荐视频、文章）：标题 + 配了同样标题的封面，从标题起另算一条
        elif p and p not in holders:
            segs[-1].append(p)
    return [s for s in segs if s]


CARD_PIC = re.compile(r"^\[图片：(.+)\]$")  # 图片读出来是这样（说明写在冒号后面）


VOLATILE = re.compile(r"^(赞|点赞|like[sd]?)?\s*\d[\d,.]*\s*[万wk+]*$|^刚刚$", re.I)


def match_key(line: str) -> str:
    """拼接时拿来比的那部分：去掉会变的（赞数涨了、「刚刚」变「1分钟前」），同一条前后两屏才认得出是同一条。"""
    now = datetime.now()
    parts = [p for p in line.split(SEP) if p.strip() and not VOLATILE.search(p.strip())
             and not (len(p.strip()) <= TIME_PART and time_of(p, now) is not None)]
    return normalize(SEP.join(parts)) or normalize(line)


def _whole(old: str, new: str) -> str:
    """两屏都有的同一条：用新的（赞数、时间是新的）；新的只是被屏幕边切掉一半的才留旧的。"""
    ko, kn = match_key(old), match_key(new)
    return old if len(kn) < len(ko) and (ko.startswith(kn) or ko.endswith(kn)) else new


def _cut_same(a: list[str], b: list[str]) -> None:
    """屏幕边上被切掉一半的那条（名字在上一屏、正文在这一屏）和完整的那条算同一条：一个是另一个的开头或结尾，
    就把这一屏的拿来比的字换成已读那条的。"""
    for j in (0, len(b) - 1):
        if not b or len(b[j]) < SINGLE_KEY:
            continue
        for i in range(len(a) - 1, -1, -1):
            x, y = sorted((a[i], b[j]), key=len)
            if len(x) >= SINGLE_KEY and x != y and (y.startswith(x) or y.endswith(x)):
                b[j] = a[i]
                break
    for i in (len(a) - 1,):  # 已读的最后一条只读到一半（正文在下一屏）
        if i < 0 or len(a[i]) < SINGLE_KEY:
            continue
        for j in range(len(b)):
            if b[j] != a[i] and len(b[j]) > len(a[i]) and b[j].startswith(a[i]):
                b[j] = a[i]
                break


def merge_keyed(acc: list[str], screen: list[str]) -> bool:
    """把新的一屏接到已读的后面（都按读的方向排）：在已读的结尾找和这一屏重合最长的一串（按 match_key 比），
    重合起换成这一屏的（新的赞数、边上露一半的那条换成完整的）。同样的话按位置算。返回接不接得上。"""
    if not acc or not screen:
        acc.extend(screen)
        return True
    tail = max(0, len(acc) - 2 * len(screen))
    a, b = [match_key(x) for x in acc[tail:]], [match_key(x) for x in screen]
    _cut_same(a, b)
    m = SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    joined = tail + m.a + m.size >= len(acc) - 2
    # 一条很高（长帖子）时两屏只共有边上那一条：首尾正好对上、字又够长才算接上
    single = m.size == 1 and m.b == 0 and tail + m.a + 1 == len(acc) and len(b[0]) >= SINGLE_KEY
    if (m.size >= min(2, len(screen)) and joined) or single:
        both = [_whole(acc[tail + m.a + k], screen[m.b + k]) for k in range(m.size)]
        del acc[tail + m.a:]
        acc.extend(both + screen[m.b + m.size:])
        return True
    acc.extend(screen)
    return False


INDENT = 160  # 主栏往左放宽这么多点（楼中楼缩进几层）
FRESH = 1  # 滚完至少进来这么多段新字，才拿没动的当固定栏
EDGE = 0.2  # 固定栏只在离上下边这么近（占可见高度）的地方
BOX_REFS = 8  # 量一条外框最多看它前这么多个编号
CUT_SHOWN = 40  # 一段没读全时，写出读到的最后多少字
LONG_TEXT = 60  # 分组认得少时，这么长的一段字才拿来定主栏
MAIN_FROM = 3  # 一屏至少这么多条像内容的，才分得出主栏（少了全留）
STALE_SCREENS = 15  # 连着这么多屏一条新内容都没读到（也没在加载）：不再往下耗


def dated(line: str) -> bool:
    """一条里有发布时间：评论、帖子、消息有，推荐卡片、导航没有。"""
    return any(is_dated(part) for part in line.split(SEP))


def main_column(got: list[tuple[str, str]], rect: Callable, view, col: list | None = None,
                whole: dict | None = None) -> list[tuple[str, str]]:
    """一屏里真正要读的：滚动区以外的（浏览器标签页、地址栏）不要；剩下的按主栏留（像阅读模式找正文）：
    最长的那条内容（评论、帖子正文）所在的那一栏，旁边窄栏（推荐视频、导航）不算。分不出就都留。
    栏往左放宽 INDENT：最长的常是缩进的楼中楼，顶格那条开头的名字在它左边。
    带发布时间的内容（评论、帖子）优先定栏：推荐卡片标题长，却没有发布时间。
    col：一次读取里定下的那一栏 [外框, 是否按带时间的定的]（空列表 = 还没定，定了放进去）：每屏各挑最长的会在
    评论栏和推荐栏之间跳。先按没时间的定了、后来出现带时间的另一栏：换过去（col 里多放一个 "switched"）。"""
    boxes = []
    for ref, text in got:
        try:
            r = rect(ref)
        except (LiveError, KeyError):
            r = None
        if r is not None and view is not None and (r[1] + r[3] <= view[1] or r[1] >= view[1] + view[3]
                                                   or r[0] + r[2] <= view[0] or r[0] >= view[0] + view[2]):
            continue  # 在滚动区外面：程序自己的栏
        boxes.append((ref, text, r))
    timed = [(ref, text, r) for ref, text, r in boxes if r is not None and is_item(text) and dated(text)]
    if col and (col[1] or not timed or inside(timed, col[0])):
        x = col[0]
    else:
        items = timed or [(ref, text, r) for ref, text, r in boxes if r is not None and is_item(text)]
        if not timed and len(items) < MAIN_FROM:  # 分组认得少：拿最长的一段字定栏（正文、简介）
            items = [(ref, text, r) for ref, text, r in boxes if r is not None and len(text) >= LONG_TEXT]
        if not items:
            return [(ref, text) for ref, text, _r in boxes]
        # 正文那栏：字多、又宽（整条的外框）；推荐卡片标题长但窄，导航宽但字少
        ref, _t, x = max(items, key=lambda it: len(it[1]) * ((whole or {}).get(it[0]) or it[2])[2])
        x = (whole or {}).get(ref) or x
        if col is not None:
            switched = bool(col)
            col[:] = [x, bool(timed)] + (["switched"] if switched else [])
    return [(ref, text) for ref, text, r in boxes if r is not None and overlaps(r, x)]


def in_view(seen: dict, rect: Callable, view) -> dict:
    """只留滚动区里的：程序自己的栏（标签页、地址栏）不先去掉，会和屏上最后一条连成一行，把主栏也量错。"""
    if view is None:
        return seen

    def outside(ref: str) -> bool:
        try:
            r = rect(ref)
        except (LiveError, KeyError):
            return False
        return r is not None and (r[1] + r[3] <= view[1] or r[1] >= view[1] + view[3]
                                  or r[0] + r[2] <= view[0] or r[0] >= view[0] + view[2])

    kept = {ref: text for ref, text in seen.items() if not outside(ref)}
    return kept or seen


def overlaps(r, x) -> bool:
    """这个框落在栏里（栏往左放宽 INDENT）。"""
    return r[0] < x[0] + x[2] and r[0] + r[2] > x[0] - INDENT


def inside(found: list, x) -> bool:
    """带时间的内容都在已定的栏里（看中线：宽的评论框往往擦到旁边栏的边）：不用换栏。"""
    return all(x[0] - INDENT <= r[0] + r[2] / 2 <= x[0] + x[2] for _ref, _text, r in found)


def entry_boxes(seen: dict, groups: dict, rect: Callable) -> dict[str, tuple]:
    """每一条（entries 连成一行的那些编号）的整个外框，按第一个编号存；量前 BOX_REFS 个。"""
    out: dict[str, tuple] = {}
    first, last, n = None, object(), 0
    for ref in seen:
        g = groups.get(ref)
        if g is None or g != last or first is None:
            first, n = ref, 0
        last = g
        n += 1
        if n > BOX_REFS:
            continue
        try:
            r = rect(ref)
        except (LiveError, KeyError):
            r = None
        if r is None or r[2] <= 0:
            continue
        if first not in out:
            out[first] = r
        else:
            a = out[first]
            x0, y0 = min(a[0], r[0]), min(a[1], r[1])
            out[first] = (x0, y0, max(a[0] + a[2], r[0] + r[2]) - x0, max(a[1] + a[3], r[1] + r[3]) - y0)
    return out



def spots_of(got: list[tuple[str, str]], rect: Callable) -> dict[str, float]:
    """一屏里每段字在屏幕上的上沿。"""
    out = {}
    for ref, text in got:
        try:
            r = rect(ref)
        except (LiveError, KeyError):
            r = None
        if r is not None:
            out[text] = r[1]
    return out


def pinned(before: dict[str, float], now: dict[str, float], box=None) -> set[str]:
    """滚了一屏，新内容进来了，同样的字还在同一个位置、贴着上下边：固定在屏幕上的栏（导航、悬浮的输入框）。"""
    if not before or sum(1 for t in now if t not in before) < FRESH:
        return set()  # 没滚动、或者没进来新东西：分不出
    if box is not None:
        top, bottom = box[1] + EDGE * box[3], box[1] + (1 - EDGE) * box[3]
    else:
        top, bottom = float("inf"), float("-inf")
    return {t for t, y in now.items() if t in before and abs(before[t] - y) < 1 and not top < y < bottom}


def target_ref(seen: dict, target: str | None) -> str | None:
    """滚哪一块：写了 target 就是它（编号或字），没写对着整页。"""
    return next((r for r, t in seen.items() if target in (r, t)), None) if target else None


def reply_cap(arg) -> int:
    """replies：none / 0 = 楼中楼都不点开；all = 全部点开；数字 = 回复不超过这么多条的才点开；不写 REPLY_CAP。"""
    if arg is None or arg == "":
        return REPLY_CAP
    text = str(arg).strip().casefold()
    if text in ("none", "no", "不看", "不要", "false"):
        return 0
    if text in ("all", "全部", "都看", "true"):
        return ALL_REPLIES
    try:
        return max(0, int(float(text)))
    except ValueError:
        return REPLY_CAP


def counted(lines: list[str]) -> int:
    """读到了几条：像一条条内容（有名字、正文……好几段）的有几条就按它数；都是单段的字（有的聊天程序）按行数。"""
    items = sum(1 for line in lines if is_item(line))
    return items if items >= 3 else sum(1 for line in lines if len(line.strip()) >= 2)


def fold_count(texts: list[str], at: int) -> int | None:
    """这个「回复」控件说了有几条回复：它自己的字里有，或者紧挨着的那段字里有（「共548条回复，」「点击查看」分成两段）。"""
    for i in (at, at - 1, at + 1):
        if 0 <= i < len(texts) and (n := count_of(texts[i])) is not None:
            return n
    return None


def up_to(feed: list[dict], limit: int) -> list[dict]:
    """要多少条就留多少条（最后一屏常多读进来几条）：认出了记录的按认出的数，夹在中间没认出的跟着留。"""
    known = any(f.get("known") for f in feed)
    n = 0
    for i, f in enumerate(feed):
        n += 1 if f.get("known") or not known else 0
        if n >= limit:
            return feed[:i + 1]
    return feed


def seconds_of(arg) -> float:
    try:
        got = float(arg)
    except (TypeError, ValueError):
        return READ_SECONDS
    return max(5.0, min(got, SECONDS_MAX)) if got > 0 else READ_SECONDS


def _open_ended(a: dict, limit: int | None) -> bool:
    """没有写读到哪为止（条数、时间、结尾标记、认得出的日子都没有），也不是接着读。"""
    if limit is not None or a.get("more") or a.get("seconds") or a.get("to"):
        return False
    now = datetime.now()
    return all(cutoff_of(str(a.get(k) or ""), now) is None for k in ("since", "from"))


def limit_of(arg) -> int | None:
    try:
        got = int(float(arg))
    except (TypeError, ValueError):
        return None
    return got if got > 0 else None


class ScrollReadTools:
    """read_all：边滚边读。"""

    _cancel: threading.Event
    _prices: dict[str, str]  # 这次读到的：哪一句是什么价（row_facts.prices_near）
    _read_text: Callable[[np.ndarray], str] | None
    read_words: Callable[[str], dict] | None
    _begin: Callable[..., Any]
    _check: Callable[[], None]
    _sleep: Callable[[float], None]
    _touch: Callable[[], None]
    _progress: Callable[..., None]
    _where: Callable[..., float | None]
    _seek: Callable[..., str]
    _wait_loading: Callable[..., bool]
    _read_long: Callable[..., str]
    _read_listing: Callable[..., str | None]
    _keep_places: Callable[..., None]

    def _read_all(self, run: Run, d, driver: Driver, viewed: dict) -> str:
        a = d.args
        if (whole := console.whole(self, run, d, driver)) is not None:
            return whole
        direction = "up" if str(a.get("direction", "")).casefold() == "up" else "down"
        target = str(a.get("target", "")) or None
        start, stop = marker(str(a.get("from") or "")), marker(str(a.get("to") or ""))
        since = as_asked(str(a.get("since") or ""), run.text)
        clock = ClockSpan.of(str(a.get("from") or ""), str(a.get("to") or "")) if not since else None
        if clock is not None and direction == "up":  # 一长列带钟点的往上读：也按钟点认，从头往下；聊天往上翻的照旧
            direction, clock = ("down", clock) if many_clocks(t for _, t in driver.elements()) else ("up", None)
        if since:  # 按时间定到哪：从新的那头往旧的读，比要的时间早的那条就是尽头
            if direction == "up":
                start = end_marker(start, since)
            else:
                stop = end_marker(stop, since)
        if clock is not None:  # 两头写的是钟点（12:00 到 18:00）：按每一条的钟点认，不按字面找
            start = stop = None
        ranged = start is not None or stop is not None
        limit, budget, cap = limit_of(a.get("limit")), seconds_of(a.get("seconds")), reply_cap(a.get("replies"))
        # 按钟点读的也限：列表不是按钟点排时，等不到「过了」
        if _open_ended(a, limit) or (clock is not None and not (a.get("more") or a.get("seconds"))):
            budget = FIRST_LEG
        step = self._begin(run, "按范围读" if ranged or clock is not None else "从头读到尾", d.think, "scroll")
        # 程序自己加的（whole_list）：停在中段的先回到最上面
        at_top = bool(a.get("from_top")) and hasattr(driver, "scroll_edge") and bool(driver.scroll_edge("up"))
        part = getattr(self, "_list_part", None)  # 上次没读完的列表：接着它读
        go_on = bool(a.get("more")) and part is not None and part[0] == program_of(driver)
        if not (a.get("picture") or (a.get("more") and not go_on) or clock is not None) and direction == "down" and start is None:
            notes: list[str] = []
            if a.get("sort") and getattr(driver, "device_list", lambda: None)() is not None:
                notes.append(self._sort_by(driver, str(a["sort"])))
            if (told := self._read_listing(run, driver, viewed, stop, limit, budget, cap, notes, go_on)) is not None:
                return told
        if self._read_text is not None and (a.get("picture") or blind(driver.elements()) or from_picture(driver)):
            more = bool(a.get("more"))
            if clock is not None:
                return self._read_long(driver, viewed, direction, target, step, run=run, clock=clock, more=more)
            older, newer = day_range(as_asked(str(a.get("from") or ""), run.text) or since, str(a.get("to") or ""))
            if older is not None and (a.get("from") or direction == "up"):  # 按日子读（「昨天」到「今天」）：按时间认，不按字面认
                start, stop = older, newer or stop
            elif older is not None and newer is not None:
                stop = older
            way = "up" if start is not None else direction
            return self._read_long(driver, viewed, way, target, step, start, stop, run=run, newest=newer, more=more)
        program = program_of(driver)
        words = compile_words(self._words_here(driver, program))
        notes = []
        if a.get("sort"):
            notes.append(self._sort_by(driver, str(a["sort"])))
        if a.get("from") and direction == "down" and label_order([t for _, t in driver.elements()]) == 1:
            older, newer = day_range(as_asked(str(a["from"]), run.text), str(a.get("to") or ""))  # 「从昨天起」：聊天按时间认
            if older is not None:
                start, stop = older, newer or stop
        by_time = bool(since) and direction == "down" and start is None  # 还没看出哪头是新的：先当新的在上
        for mark in (start, stop):
            self._by_labels(mark, driver)
        if by_time and label_order([t for _, t in driver.elements()]) == 1:  # 旧的在上（聊天）：那个时间是开头，往下读到底
            start, stop, by_time = end_marker(None, since), marker(str(a.get("to") or "")), False
            self._by_labels(start, driver)
        top = False
        if ranged:
            where = self._seek(run, driver, start, target)
            if where == "lost":
                self._touch()
                return (f"按范围读：上下都翻到头了也没看到「{said(start)}」，没有读。"
                        "看看画面上这个标记实际是怎么写的（日期的写法、名字），换个写法再读")
            top, direction = where == "top", "down"
        cursors: dict = self.__dict__.setdefault("_read_cursors", {})
        prior = list(cursors.get(program, [])) if a.get("more") else []
        acc, base = list(prior), len(prior)
        self._prices = {}
        opened: set[str] = set()
        skipped: dict[str, int] = {}  # 没点开的楼：哪个控件 → 有几条回复
        began = time.monotonic()
        gaps, stalls, why = 0, 0, ""
        tail = ListEnd(driver, direction, lambda: self._where(driver, direction, None), self._sleep,
                       lambda now: self._wait_loading(driver, now))
        fresh_n, stale = 0, 0  # 读到的条数、连着几屏没多出新的
        frame = window_of(driver)
        places = ScreenPlaces(frame[1] if frame else 0.0)
        by, height = getattr(driver, "scroll_by", None), view_of(driver, None)
        view = self._view_box(driver, target)
        rates: list[float] = []  # 滚 1 点内容实际走几点（两屏都在的控件量出来的）
        last = 0.0  # 上一下按距离滚了多少点
        touch = getattr(driver, "touch", lambda: False)()
        once = min(READ_SHARE, STROKE_MAX) if touch else READ_SHARE  # 触屏：一笔划得完
        share, bridge, gap_dist = once, True, 0.0  # 每下滚多少；这一屏接不上时能不能退回去补读；退多远
        page_url = getattr(driver, "page_url", lambda: "")() or ""
        netcap = getattr(self, "netcap", None)
        api: api_list.ApiFeed | None = None
        # 按时间读（只写了 since）也行：接口里每条都有准确时间，翻到比它早的就停
        cut = cutoff_of(since, datetime.now()) if since and not a.get("to") and start is None else None
        api_cut = cut.timestamp() if cut is not None else None
        api_on = (netcap is not None and bool(page_url) and (not ranged or api_cut is not None) and not base
                  and direction == "down")
        api_since, api_at = api_list.wall_start(run), 0.0
        want_kind = api_list.wanted_kind(str(a.get("target") or ""), run.text)
        mode = getattr(driver, "reading", None)
        with mode() if mode is not None else nullcontext():
            if clock is not None and clock.start is not None and by is not None and height > 0 and not base:
                began_there = seek(TreeSight(
                    driver, target_ref(dict(driver.elements()), target), height,
                    lambda: in_view(dict(driver.elements()), getattr(driver, "rect", lambda _r: None), view),
                    lambda was: self._quick_settle(driver, was), READ_ALL_MAX), clock, once, self._check)
                if not began_there:
                    notes.append("开头没翻到，前面还有没读的，回答时照实说")
                began = time.monotonic()  # 跳过去不算在读的时间里
            before = seen = dict(driver.elements())  # before：最近一次滚动之前的那一屏
            column: list = []  # 这次读的是哪一栏（第一屏定下）
            fixed: set[str] = set()  # 页面滚了它不动的（顶上固定的导航栏、评论输入栏）：不是内容
            last_spots: dict[str, float] = {}
            for _ in range(READ_ALL_MAX):
                self._check()
                screen_cards.keep(run, driver, seen.items())
                body = in_view(seen, getattr(driver, "rect", lambda _r: None), view)
                got = main_column(self._entries_of(driver, body), getattr(driver, "rect", lambda _r: None), view,
                                  column, self._boxes_of(driver, body, column))
                if "switched" in column:  # 先前锁错了栏（推荐、导航）：那栏读进来的不要，从这一屏重新接
                    column.pop()
                    del acc[base:]
                    last_spots, fixed = {}, set()
                spots = spots_of(got, getattr(driver, "rect", lambda _r: None))
                fixed |= pinned(last_spots, spots, view or frame)
                last_spots = spots
                got = [(r, t) for r, t in got if t not in fixed]
                rate = sorted(rates)[len(rates) // 2] if rates else 1.0
                sign = -1.0 if direction == "up" else 1.0
                places.add(got, getattr(driver, "rect", lambda _r: None), sign * last * rate if last else None)
                if last and places.moved is not None and abs(places.moved) >= STILL_MOVE:
                    rates.append(abs(places.moved) / last)
                gap_dist, last = last, 0.0
                remember_viewed(viewed, got)
                lines = screen_lines([t for _, t in got], words)
                ordered = lines[::-1] if direction == "up" else lines
                had = len(acc)
                # 两屏有共同的控件（量得出滚了多少）就是连着的：字对不上也不算漏
                if not merge_keyed(acc, ordered) and had and places.moved is None:
                    if bridge and by is not None and gap_dist:  # 和上一屏接不上：退回半下补读中间那段，以后多留重叠
                        del acc[len(acc) - len(ordered):]
                        seen = self._bridge(driver, acc, direction, gap_dist, target_ref(seen, target), by, words, seen, view,
                                            column, fixed)
                        share, bridge, gap_dist = max(SHARE_MIN, share * SHARE_CUT), False, 0.0
                        continue
                    gaps += 1
                bridge, gap_dist = True, 0.0
                self._progress(run, read_progress(len(acc) - base, self._where(driver, direction, target), began))
                kinds = {r: kind_of(t, words) for r, t in seen.items()}
                if api_on and time.monotonic() - api_at >= api_list.CHECK_GAP:  # 画面上这张列表是不是某个接口的
                    api_at = time.monotonic()
                    screen = [record_of(line) for line in acc[base:] if is_item(line)]
                    api = api_list.find(netcap, page_url, api_since, screen) or \
                        api_list.by_kind(netcap, page_url, api_since, want_kind)  # 列表还没滚到画面上
                    if api is not None:
                        api_on = False  # 认出来了：拿全了就不滚了；没拿全（网站不认、看不出翻页）照旧滚，读完再补
                        if api_list.complete(netcap, api, limit, stop=self._cancel.is_set, cutoff=api_cut):
                            why = "api"
                            break
                self._prices |= row_facts.prices_near((t, r[1] + r[3] / 2) for t, r in self._placed(driver, got))
                if at_top and not (ranged or clock or limit) and (enough := ranked_rows.settled(run, acc[base:], self._prices)):
                    why = "settled"  # 本来就排好序的，要的那几个齐了：后面的只会更慢、更贵
                    notes.append(enough)
                    break
                if by_time and label_order(acc[base:]) == 1:  # 读着读着看出来是旧的在上：开头已经在读到的里面了
                    start, stop, by_time = end_marker(None, since), marker(str(a.get("to") or "")), False
                    self._by_labels(start, driver)
                if clock is not None and clock.passed("\n".join(acc[had:])):
                    why = "clock"
                    break
                if ranged and stop is not None and between(acc, start, stop)[2] \
                        and not (by_time and undecided(acc[base:], stop)):
                    why = "range"
                    break
                if limit is not None and counted(acc[base:]) >= limit and self._kept_count(driver, acc, base) >= limit:
                    why = "limit"
                    break
                if WALL in kinds.values():
                    why = "wall"
                    break
                if time.monotonic() - began > budget:
                    why = "time"
                    break
                if counted(acc[base:]) > fresh_n:
                    fresh_n, stale = counted(acc[base:]), 0
                elif stale >= STALE_SCREENS:
                    why = "stale"
                    break
                folds = [r for r in self._folds(seen, kinds, cap, opened, skipped)
                         if (not column or self._in_column(driver, r, column[0]))  # 旁边栏（推荐、导航）的展开不点
                         and not self._leaves(driver, r, seen[r], page_url)] if NO_FOLDS not in notes else []
                turns = [r for r in folds if page_turn.is_next(seen[r])]
                folds = [r for r in folds if r not in turns] or [r for r in turns if page_turn.due(driver, r, got)][-1:]
                if folds and self._open_folds(driver, folds, seen, opened):
                    if folds[0] in turns:
                        self._quick_settle(driver, seen)
                        page_turn.to_top(driver)
                    was, seen = seen, self._quick_settle(driver, seen)
                    if replaced(was, seen):  # 跳去登录了：退回来，后面的不再点开
                        back = come_back(driver, was, lambda s: self._quick_settle(driver, s))
                        if back is None:
                            why = "left"
                            break
                        seen = back
                        notes.append(NO_FOLDS)
                    continue
                ended = tail.reached(seen) if not target else None  # 界面自己报了到底：再滚一下核实
                ref = target_ref(seen, target)
                last = self._scroll_step(driver, direction, ref, by, height * share, rates, touch)
                now = self._quick_settle(driver, seen)
                if ended is not None and unchanged(ended, now) and tail.reached(now) is not None:
                    why = "end"
                    break
                moved = now != seen
                stale += 1
                if not moved and not self._wait_loading(driver, now):
                    stalls += 1
                    if stalls >= 2 or END in kinds.values():  # 滚不动、也没在加载（或写着没有更多了）：到头了
                        why = "left" if replaced(before, now) else "end"
                        break
                else:
                    stalls = 0
                    before = seen
                seen = now if moved else dict(driver.elements())
        page = acc[::-1] if direction == "up" else acc
        cursors[program] = acc
        if why == "api" and api is not None:
            if api_list.threads(netcap, api, page_url, api_since, cap, stop=self._cancel.is_set):
                notes.append("没展开的楼中楼也从接口补上了")
            return self._api_read(run, driver, viewed, api, limit, page_url, notes)
        known: dict = self.__dict__.setdefault("_read_known", {})  # 认出的各条也跟着存：接着读时前面那些还对得上
        facts = (list(known.get(program, [])) if base else []) + list(getattr(driver, "feed_facts", None) or [])
        known[program] = facts
        self._keep_places(places.index(program, view_of(driver, None), target))
        keep_in_order(viewed, page)
        items = [line for line in page if is_item(line)]  # 接着读的也连上前面读过的：卡片放这件事读到的全部
        records = with_facts([{**record_of(line), "pics": []} for line in items], items, facts)
        table = feed_table.table_of(page)
        run.feed = feed_table.to_feed(table) if table else distinct(same_list_edges(dated_only(inside_list(records))))
        if limit is not None and not base:
            run.feed = up_to(run.feed, limit)
        run.page = None  # 新读的：页面模型重新出（有抓包数据时 _with_api 里出）
        if filled := getattr(self, "_with_api", lambda *_: "")(run, driver):  # 抓到的接口数据补全名字、完整正文、时间
            notes.append(filled)
            if titled := title_list.note(self, run, driver, page_url):
                notes.append(titled)
        # 要登录：先问用户；要的条数已经够了就不提
        if why != "limit" and (login := getattr(self, "_login_note", lambda *_: "")(run, driver, why == "wall")):
            notes.append(login)
        self._touch()
        if days := day_notes(page):
            notes.append(days)
        return self._read_report(run, page, base, why, opened, skipped, gaps, limit, budget, ranged, start, stop, top,
                                 notes)

    def _api_read(self, run: Run, driver: Driver, viewed: dict, api: api_list.ApiFeed, limit: int | None,
                  page_url: str, notes: list[str]) -> str:
        """整张列表从接口拿到了：卡片、「看过的内容」都用接口的一条条。"""
        feed = api_list.to_feed(api.items)
        api.feed = feed[:limit] if limit is not None else feed
        run.feed = api.feed
        root = Path(getattr(self, "capture_dir", None) or "user_data/captures")
        if pics := api_pics.attach(run.feed, api.items, root, page_url):
            notes.append(f"接口里的配图下好了 {pics} 张，放在各条里")
        run.page = align.build(run.feed, api.items, url=page_url, site=sites.site_of(sites.host_of(page_url)))
        keep_in_order(viewed, [f"{f['who']}：{f['text']}" if f.get("who") else f["text"] for f in run.feed])
        if titled := title_list.note(self, run, driver, page_url, api, limit):
            notes.append(titled)
        enough = (limit is not None and len(run.feed) >= limit) or not api.more
        if not enough and (login := getattr(self, "_login_note", lambda *_: "")(run, driver, False)):
            notes.append(login)  # 要的都拿到了就不提：网页上别的请求（消息、收藏夹）说要登录，和这张列表无关
        self._progress(run, card_progress(f"读完了 {len(run.feed)} 条", pct=100))
        self._touch()
        tail = ("；" + "；".join(notes)) if notes else ""
        shown = [f"{f['who']}：{f['text']}" if f.get("who") else f["text"] for f in run.feed]
        return (api_list.report(api, limit) + "：内容都在「这件事里看过的内容」里，照着回答"
                + both_ends(shown) + (READ_BLOCK.format(n=len(run.feed)) if run.feed else "") + tail)

    @staticmethod
    def _kept_count(driver: Driver, acc: list[str], base: int) -> int:
        """读够了没：按交出去时整理完的条数数（去掉列表外的、重复的），和卡片上的一样多；整理不出条目就按行数。"""
        items = [line for line in acc[base:] if is_item(line)]
        if len(items) < 3:
            return counted(acc[base:])
        facts = list(getattr(driver, "feed_facts", None) or [])
        return len(distinct(dated_only(inside_list(with_facts([record_of(line) for line in items], items, facts)))))

    @staticmethod
    def _in_column(driver: Driver, ref: str, x) -> bool:
        try:
            r = driver.rect(ref)
        except (LiveError, KeyError, AttributeError):
            return True
        return r is None or overlaps(r, x)

    @staticmethod
    def _view_box(driver: Driver, target: str | None):
        """要读的那块（滚动区）在屏上的范围；说不出是 None。"""
        box = getattr(driver, "view_rect", None)
        if box is None:
            return None
        try:
            return box(target_ref(dict(driver.elements()), target) if target else None)
        except (LiveError, KeyError):
            return None

    def _words_here(self, driver: Driver, program: str) -> dict:
        """这个平台对「展开」「更多回复」的说法（程序技能里补的）：按程序名和网址认。"""
        hook = getattr(self, "read_words", None)
        if hook is None:
            return {}
        url = ""
        with suppress(LiveError, AttributeError):
            url = str(driver.page_url())  # type: ignore[attr-defined]
        try:
            return hook(f"{program} {url}".strip()) or {}
        except Exception:  # noqa: BLE001 - 补的说法拿不到就只用通用的
            return {}

    @staticmethod
    def _boxes_of(driver: Driver, seen: dict, column: list) -> dict | None:
        """栏还没定时才量每条的外框（定栏用）。"""
        rect = getattr(driver, "rect", None)
        groups = getattr(driver, "groups", None)
        if column or rect is None or groups is None:
            return None
        try:
            return entry_boxes(seen, groups(), rect)
        except LiveError:
            return None

    @staticmethod
    def _placed(driver: Driver, got: list[tuple[str, str]]) -> list[tuple[str, tuple[float, float, float, float]]]:
        """这一屏每段字和它的框；报不出框的不要。"""
        rect = getattr(driver, "rect", lambda _r: None)
        return [(t, box) for r, t in got if (box := rect(r)) is not None]

    @staticmethod
    def _entries_of(driver: Driver, seen: dict) -> list[tuple[str, str]]:
        from cyber_worker.automation.agent.tools.read import entries
        return entries(seen, getattr(driver, "groups", dict)())

    @staticmethod
    def _folds(seen: dict, kinds: dict, cap: int, opened: set[str], skipped: dict[str, int]) -> list[str]:
        """这一屏要点的「接着看」：展开全文、加载更多都点；楼中楼按回复多少；点过的不再点。按屏幕顺序。"""
        refs, texts = list(seen), list(seen.values())
        out = []
        for i, ref in enumerate(refs):
            kind = kinds.get(ref)
            if kind not in (FULL_TEXT, MORE, REPLIES) or page_turn.key(ref, texts, texts[i]) in opened:
                continue
            if kind == REPLIES:
                n = fold_count(texts, i)
                if (n if n is not None else 1) > cap:
                    skipped[ref] = n or 0
                    continue
            out.append(ref)
        return out

    @staticmethod
    def _leaves(driver: Driver, ref: str, text: str, page_url: str) -> bool:
        link = getattr(driver, "link_url", None)
        if link is None or not page_url:
            return False
        try:
            return leaves(text, link(ref), page_url)
        except (LiveError, KeyError):
            return False

    def _open_folds(self, driver: Driver, folds: list[str], seen: dict, opened: set[str]) -> bool:
        """一屏的「展开」连着点完再等一次。点前看一眼它还在不在窗口里（前面的点开以后会把它往下推）。"""
        frame = window_of(driver)
        clicked = False
        for ref in folds[:FOLDS_PER_SCREEN]:
            self._check()
            if clicked and frame is not None:
                try:
                    r = driver.rect(ref)
                except (LiveError, KeyError, AttributeError):
                    r = None
                if r is None or r[1] + r[3] > frame[1] + frame[3] or r[1] < frame[1]:
                    break  # 被推出窗口了：下一屏再点
            opened.add(page_turn.key(ref, list(seen.values()), seen[ref]))
            part = clickable_words(seen[ref])
            try:
                click_part = getattr(driver, "click_part", None)
                if part and click_part is not None:  # 落在这行真正能点的那几个字上（「点击查看」），不在整行里随便点
                    click_part(ref, part)
                else:
                    driver.click(ref)
            except LiveError:
                continue
            clicked = True
        return clicked

    def _bridge(self, driver: Driver, acc: list[str], direction: str, dist: float, ref, by, words: dict,
                seen: dict, view=None, column: list | None = None, fixed: set | None = None) -> dict:
        """退回半下读中间那一屏接上，再滚回来；返回滚回来以后的画面（下一圈照常和它拼）。"""
        back = "down" if direction == "up" else "up"
        by(back, dist / 2, ref)
        mid = self._quick_settle(driver, seen)
        got = main_column(self._entries_of(driver, mid), getattr(driver, "rect", lambda _r: None), view, column,
                          self._boxes_of(driver, mid, column or []))
        lines = screen_lines([t for _, t in got if t not in (fixed or set())], words)
        merge_keyed(acc, lines[::-1] if direction == "up" else lines)
        by(direction, dist / 2, ref)
        return self._quick_settle(driver, mid)

    def _quick_settle(self, driver: Driver, seen: dict) -> dict:
        """点完、滚完等画面出来就读，不盯一闪而过的提示（驱动在动作里已经等到变化了）。"""
        steady(driver, self._sleep, self._cancel.is_set)
        now = dict(driver.elements())
        end = time.monotonic() + READ_SETTLE
        change = getattr(driver, "next_change", None)
        while now == seen and time.monotonic() < end and not self._cancel.is_set():
            got = change(min(SETTLE_STEP * 3, end - time.monotonic())) if change is not None else None
            if got is None:
                self._sleep(SETTLE_STEP)
            elif got is False:
                break
            now = dict(driver.elements())
        loading = getattr(driver, "loading", None)
        if callable(loading):  # 网页还在加载（滚到底刚触发下一批）：加载完再读，不读一半
            end = time.monotonic() + LOAD_READ
            while time.monotonic() < end and not self._cancel.is_set() and loading():
                if change is None or change(SETTLE_STEP * 3) is None:
                    self._sleep(SETTLE_STEP)
            now = dict(driver.elements())
        return now

    @staticmethod
    def _scroll_step(driver: Driver, direction: str, ref, by, height: float, rates: list[float],
                     touch: bool = False) -> float:
        """滚一下：说得出看得见多高就按距离滚 height（已乘好比例，再按量过的比例修正），返回滚了多少点；
        说不出就翻一页，返回 0。"""
        if by is not None and height > 0:
            rate = sorted(rates)[len(rates) // 2] if rates else 1.0
            dist = height / max(rate, 0.2)
            if touch:  # 一笔划得完的，不为了补那一点点拆成两笔
                dist = min(dist, driver.view_height(ref) * STROKE_MAX)  # type: ignore[attr-defined]
            by(direction, dist, ref)
            return dist
        driver.scroll(direction, 5, ref)
        return 0.0

    def _sort_by(self, driver: Driver, word: str) -> str:
        """读之前换排序（最新 / 最热）：画面上（或整页里）找写着这个的按钮点一下。找不到照原来的顺序读。"""
        want = normalize(word)
        seen = dict(driver.elements())
        hits = [(r, t) for r, t in seen.items() if want and want in normalize(t) and len(t) <= len(word) + SORT_EXTRA]
        if not hits:
            with suppress(LiveError, AttributeError, TypeError):
                driver.find(word)
                items: list = getattr(driver, "found_items", lambda: [])()
                hits = [(r, t) for r, t in items if r and want in normalize(t) and len(t) <= len(word) + SORT_EXTRA]
        if not hits:
            return f"画面上没找到「{word}」这个排序，按页面原来的顺序读的"
        ref = min(hits, key=lambda h: len(h[1]))[0]
        with suppress(LiveError, AttributeError, TypeError):
            if getattr(driver, "selected", lambda r: None)(ref):  # 已经是这个排序（模型自己先点过）：再点可能切回去
                return f"已经是按「{word}」排的"
        try:
            driver.click(ref)
        except LiveError:
            return f"「{word}」排序按不下去，按页面原来的顺序读的"
        self._quick_settle(driver, seen)
        return f"先换成按「{word}」排"

    @staticmethod
    def _by_labels(mark, driver: Driver) -> None:
        """时间单独占一行的（聊天）：只认这些时间标签，正文里说的「周六」「25 号」不算。"""
        if hasattr(mark, "labels") and sum(is_label(t) for _, t in driver.elements()) >= 2:
            mark.labels = True

    def _read_report(self, run: Run, page: list[str], base: int, why: str, opened: set[str], skipped: dict[str, int],
                     gaps: int, limit: int | None, budget: float, ranged: bool, start, stop, top: bool,
                     notes: list[str]) -> str:
        new = len(page) - base
        extra = list(notes)
        if skipped:
            total = sum(skipped.values())
            extra.append(f"有 {len(skipped)} 楼的回复没点开（" + (f"共约 {total} 条，" if total else "")
                         + "要看写 replies：数字 = 回复不超过这么多条的才点开，all = 全部）")
        if gaps:
            extra.append(f"有 {gaps} 处前后两屏没接上，那里可能漏了")
        if cut := next((line for line in page if line.rstrip().endswith(CLIPPED)), ""):
            tail_of = cut.rstrip().removesuffix(CLIPPED)[-CUT_SHOWN:]
            extra.append(f"有一段太长没读全：只读到「{tail_of}」，后面的没看到。回答时照实说读到了哪里，不能说全部看完了")
        if new > MANY:
            extra.append("条数多：要归纳、挑某一类的，用 extract 一块块一起挑")
        tail = ("；" + "；".join(extra)) if extra else ""
        again = "要接着往下读：read_all 写 more: true（从停下的地方接着读，读过的不再算）"
        if ranged:
            part, a_ok, b_ok = between(page, start, stop)
            self._progress(run, card_progress(f"读完了 {len(part)} 条", pct=100))
            return range_report(part, start, stop, a_ok or (start is None and top), b_ok or (stop is None and why == "end"),
                                gaps, bottom=why == "end") + tail
        self._progress(run, card_progress(f"读完了 {new} 条", pct=100 if why == "end" else None))
        count = COUNT_NOTE.format(n=new) + (f"，接着上次读的，前面已读 {base} 段" if base else "")
        shown = [f"{f['who']}：{f['text']}" if f.get("who") else f["text"] for f in run.feed]
        ranked = ranked_rows.told(run, lines=page, prices=getattr(self, "_prices", {}))
        place = (f"{ranked}看过的内容都在「这件事里看过的内容」里（按页面从上到下排），"
                 f"{screen_cards.how_to_answer(run)}{both_ends(shown or page)}"
                 + (READ_BLOCK.format(n=len(run.feed)) if run.feed else ""))
        if why == "settled":
            return f"滚动读（{SETTLED}；{count}）：{place}。直接照它回答，不用再往下读，也不用说没读全{tail}"
        if why == "clock":
            return f"滚动读（要的那几个钟点都过了，读到这里为止；{count}）：{place}。前后多带的按钟点挑{tail}"
        if why == "end":
            return f"滚动读全部（{END_MARK}，点开了 {len(opened)} 处折叠，{count}）：{place}{tail}"
        if why == "limit":
            return f"滚动读（读够了 {limit} 条就停了，后面还有；{count}）：{place}。{again}{tail}"
        if why == "stale":
            return (f"滚动读（连着滚了 {STALE_SCREENS} 屏都没有新内容，先读到这里；{count}）：{place}。"
                    f"回答时照实说只看了这些；{again}{tail}")
        if why == "wall":
            return f"滚动读（再往下要登录才能看，读到这里为止；{count}）：{place}{tail}"
        if why == "left":
            return f"滚动读（{LEFT}；{count}）：{place}。回答时照实说没读全{tail}"
        if why == "time":
            return (f"滚动读（读了 {budget:.0f} 秒还没到头，先读到这里；{count}）：{place}。"
                    f"够回答就直接往下做，照实说只看了这些；不够再{again.removeprefix('要')}{tail}")
        return f"滚动读全部：读了 {READ_ALL_MAX} 次还没到头，内容可能一直加载不完（{count}）。看过的内容见上面。{again}{tail}"
