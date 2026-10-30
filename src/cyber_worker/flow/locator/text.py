"""按文字定位：在窗口里认出的字（vision/ocr）中找要点的那段，算出这次该点哪里（点击处相对文字的位置和录制时一样）。"""

from __future__ import annotations

import difflib
import math
import unicodedata
from collections.abc import Callable

import numpy as np

from cyber_worker.flow.locator.icon import Located
from cyber_worker.flow.schema import Click, Hover
from cyber_worker.flow.vision.ocr import TextBox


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


def closest_text(boxes: list[TextBox], want: str) -> str:
    """认出的字里最像 want 的那段（相似度太低就不算）：找不到时告诉用户画面里有什么。"""
    needle = normalize(want)
    best, score = "", 0.5
    for b in boxes:
        s = difflib.SequenceMatcher(None, needle, normalize(b.text)).ratio()
        if s > score:
            best, score = b.text, s
    return best


def locate_text(step: Click | Hover, text: str, shot: np.ndarray, scale: float,
                read: Callable[[np.ndarray], list[TextBox]]) -> Located:
    """text：要找的字（变量已经替换好）。read：认字（Ocr.read），传进来方便测试。
    有好几处都对得上时，选离录制时位置最近的那个。"""
    t = step.text_target
    ox = oy = 0
    if t.region is not None:  # 只认这块区域：快，也不会被别处同样的字带偏
        r = t.region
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
