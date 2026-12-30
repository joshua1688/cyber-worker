"""按文字定位：在窗口里认出的字（vision/ocr）中找要点的那段，算出这次该点哪里（点击处相对文字的位置和录制时一样）。"""

from __future__ import annotations

import difflib
import math
import re
import unicodedata
from collections.abc import Callable

import numpy as np

from cyber_worker.automation.locator.icon import Located
from cyber_worker.automation.schema import Click, Hover, Region, TextTarget
from cyber_worker.automation.vision.ocr import TextBox

NEAR_X, NEAR_Y = 160, 120  # 执行时先在录制位置周围这么大一圈里认字（点）：小块认得快，找不到再认整个窗口
ROW_REACH = 120  # 录制时点在同一行、离字这么近（点）也算点的是这段字：点头像、点这一行的空白处
TITLE_GAP, TITLE_ALIGN = 6, 8  # 正上方挨着（间隔不到这么多点）、左边对齐的那行字是同一项的标题（会话名字在消息上面）
ELLIPSIS = ("…", "...", "⋯")  # 名字太长显示不全时末尾的省略号
# 开头单独一个字母再空格、后面是中文：多半是图标被认成了字母（「G 编辑个性签名」的 G 是一支笔）
ICON_PREFIX = re.compile(r"^[A-Za-z]\s+(?=[^\x00-\x7f])")
# 每次都不一样的字不能拿来找：时间、日期、未读数。去掉「昨天」「星期二」「下午」这类词以后只剩数字和符号的都算
# （「昨天 21:30」「下午 3:05」「10/28」「99+」「3 分钟前」）
_DAY_WORDS = re.compile(r"昨天|今天|前天|刚刚|(星期|周)[一二三四五六日天]|上午|下午|中午|晚上|凌晨|早上|(秒|分钟|小时|天)前")
_VOLATILE_REST = re.compile(r"[\d\s:：/.\-+%·]*")


def volatile(text: str) -> bool:
    """每次都不一样的字：时间、日期、未读数（「10:32」「昨天 21:30」「99+」）。"""
    return bool(_VOLATILE_REST.fullmatch(_DAY_WORDS.sub("", text)))


def _norm_char(ch: str) -> str:
    """比较用的样子：全角转半角、不分大小写、空白不算。"""
    return "".join(c for c in unicodedata.normalize("NFKC", ch).casefold() if not c.isspace())


def normalize(text: str) -> str:
    return "".join(_norm_char(c) for c in text)


def _width(ch: str) -> int:
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def _span(box: TextBox, want: str, match: str) -> tuple[float, float] | None:
    """want 在这一行字里的横向范围（相对框左边，像素）；对不上返回 None。
    contains 时按字宽（汉字算两个英文字母宽）估出那几个字的位置，点在它们上面，不是整行的中间。"""
    norm, owner = [], []  # 规范化以后的每个字 → 原文第几个字
    for i, ch in enumerate(box.text):
        for c in _norm_char(ch):
            norm.append(c)
            owner.append(i)
    hay, needle = "".join(norm), normalize(want)
    if not needle:
        return None
    if match == "exact":
        return (0.0, box.w) if hay == needle else None
    at = hay.find(needle)
    if at < 0:
        return None
    first, last = owner[at], owner[at + len(needle) - 1]
    widths = [_width(c) for c in box.text]
    unit = box.w / max(sum(widths), 1)
    return sum(widths[:first]) * unit, sum(widths[:last + 1]) * unit


def matches(box: TextBox, want: str, match: str = "exact") -> bool:
    """这一段字对不对得上 want（规则同执行时）。"""
    return _span(box, want, match) is not None


def closest_text(boxes: list[TextBox], want: str) -> str:
    """认出的字里最像 want 的那段（相似度太低就不算）：找不到时告诉用户画面里有什么。"""
    needle = normalize(want)
    best, score = "", 0.5
    for b in boxes:
        s = difflib.SequenceMatcher(None, needle, normalize(b.text)).ratio()
        if s > score:
            best, score = b.text, s
    return best


def in_points(boxes: list[TextBox], scale: float) -> list[TextBox]:
    """认字的结果从像素换成点（窗口内坐标）。"""
    return [TextBox(b.text, round(b.x / scale, 1), round(b.y / scale, 1), round(b.w / scale, 1),
                    round(b.h / scale, 1), b.score) for b in boxes]


def target_of(box: TextBox) -> TextTarget:
    """按这一段字找（box 是点）：开头被认成字母的图标、显示不全时末尾的省略号都去掉，改成「包含」。
    去掉的部分连同它在框里占的宽度一起去掉（按字宽算）：执行时「包含」点的是剩下这几个字的中间，两边得是同一个参照。"""
    line = box.text.strip()
    unit = box.w / max(sum(_width(c) for c in line), 1)
    text, match, x = line, "exact", box.x
    if icon := ICON_PREFIX.match(text):
        x = round(box.x + sum(_width(c) for c in icon.group()) * unit, 1)
        text, match = text[icon.end():], "contains"
    for e in ELLIPSIS:
        if text.endswith(e):
            text, match = text[: -len(e)].rstrip(), "contains"
            break
    w = box.w if text == line else round(sum(_width(c) for c in text) * unit, 1)
    return TextTarget(text=text, match=match, x=x, y=box.y, w=w, h=box.h)


def usable(text: str) -> bool:
    """这段字能不能拿来找：至少两个字，不是时间、日期、未读数这种每次都不一样的（也不是把头像认成的「0」）。"""
    t = target_of(TextBox(text, 0, 0, 0, 0, 1)).text
    return len(normalize(t)) >= 2 and not volatile(t)


def text_at(boxes: list[TextBox], x: float, y: float) -> TextBox | None:
    """点 (x, y) 点的是哪一段字（都是点）：点在字上，或者同一行、离字不远（点头像、点这一行的空白处）。
    只看能拿来找的字（usable）：圆角头像常被认成「0」，点头像时要找的是旁边的名字。"""
    def gap(b: TextBox) -> float:
        return max(b.x - x, 0, x - (b.x + b.w))

    inside = [b for b in boxes if b.y - 4 <= y <= b.y + b.h + 4 and usable(b.text)]
    near = [b for b in inside if gap(b) <= ROW_REACH]
    box = min(near, key=lambda b: (gap(b), abs(b.center[1] - y)), default=None)
    return None if box is None else title_of(box, boxes)


def title_of(box: TextBox, boxes: list[TextBox]) -> TextBox:
    """这一项的第一行：会话列表一行有两行字，上面是名字，下面是最后一条消息（每来一条消息就变）。
    正上方紧挨着、左边对齐的那行就是同一项的标题，一直往上找。菜单项之间隔得开，不会被当成一项。"""
    while True:
        above = [b for b in boxes if b is not box and usable(b.text) and abs(b.x - box.x) <= TITLE_ALIGN
                 and -TITLE_GAP <= box.y - (b.y + b.h) <= TITLE_GAP and b.y < box.y]
        if not above:
            return box
        box = max(above, key=lambda b: b.y)


def suggest(boxes: list[TextBox], x: float, y: float) -> TextTarget | None:
    """录制时：这次点击能不能按文字找（boxes 是点）。点的是一段字、字是固定的（不是时间、未读数）、
    窗口里只有这一处对得上，才按它找；否则返回 None，保持原样。"""
    box = text_at(boxes, x, y)
    if box is None:
        return None
    t = target_of(box)
    if sum(_span(b, t.text, t.match) is not None for b in boxes) != 1:
        return None
    return t


def locate_text(step: Click | Hover, text: str, shot: np.ndarray, scale: float,
                read: Callable[[np.ndarray], list[TextBox]]) -> Located:
    """text：要找的字（变量已经替换好）。read：认字（Ocr.read），传进来方便测试。
    有好几处都对得上时，选离录制时位置最近的那个。记了录制时的位置、又没限定区域的，先在那附近认，
    找不到再认整个窗口（会话列表里的名字多半就在原处附近，小块认得快）。"""
    t = step.text_target
    if t.region is None and t.box is not None:
        bx, by, bw, bh = t.box
        near = Region(x=max(0.0, bx - NEAR_X), y=max(0.0, by - NEAR_Y), w=bw + 2 * NEAR_X, h=bh + 2 * NEAR_Y)
        loc = _locate(step, text, shot, scale, read, near)
        if loc.found:
            return loc
    return _locate(step, text, shot, scale, read, t.region)


def _locate(step: Click | Hover, text: str, shot: np.ndarray, scale: float,
            read: Callable[[np.ndarray], list[TextBox]], region: Region | None) -> Located:
    t = step.text_target
    ox = oy = 0
    if region is not None:  # 只认这块区域：快，也不会被别处同样的字带偏
        r = region
        ox, oy = max(0, int(r.x * scale)), max(0, int(r.y * scale))
        shot = shot[oy:int((r.y + r.h) * scale), ox:int((r.x + r.w) * scale)]
    boxes = read(shot) if shot.size else []
    hits = []
    for b in boxes:
        span = _span(b, text, t.match)
        if span is not None:
            cx = (ox + b.x + (span[0] + span[1]) / 2) / scale
            cy = (oy + b.y + b.h / 2) / scale
            hits.append((cx, cy, b.score))
    if not hits:
        return Located(False, closest=closest_text(boxes, text))
    # 录制时字的中心；没记就拿点击处当参照，点在字的正中间
    rx, ry = (t.x + t.w / 2, t.y + t.h / 2) if t.box else (step.x, step.y)
    cx, cy, score = min(hits, key=lambda h: math.hypot(h[0] - rx, h[1] - ry))
    dx, dy = round(cx - rx, 1), round(cy - ry, 1)
    return Located(True, round(step.x + dx, 1), round(step.y + dy, 1), dx, dy, round(score, 3), len(hits))
