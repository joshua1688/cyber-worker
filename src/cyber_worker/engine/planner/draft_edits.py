"""交差被退回以后只改几处（draft edits）：模型写「原稿里的哪几个字换成什么」，程序替换进原稿，不用整篇重写。

一份长回答重写一遍要一两分钟，要改的往往只是一个数、一句话。
"""
from __future__ import annotations

import re

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from cyber_worker.engine.planner.situation import Rejected

# 长回答被哪条规矩退回都带上这句：只改几处，不整篇重写
ONLY_EDIT = ("你写的这份程序留着：能只改几处就 finish 里只写 edits：[{old: 抄原稿里要换的字, new: 换成什么}]，不写 result；"
             "要先去查、去做的就先做")
KEEP_FROM = 400   # 这么长的回答才留着改，短的重写更快
NEARLY = 90       # 抄错一两个字也认得出是原稿里的哪一段（0–100）
NEARLY_FROM = 12  # 这么长才放宽，短的容易认错地方
ALIKE = 40        # 像到这个程度（0–100）才说是同一处
LINE_SHOWN = 160  # 告诉它现在那一行时最多给几个字
OLD_SHOWN = 30  # 退回的话里引原文最多几个字
_LOOSE = r"(?:\s|\*|[\[【［]\d{1,2}[\]】］])*"  # 抄原稿时常漏掉的：空格、加粗的星号、出处编号
_SKIP = re.compile(_LOOSE)


def _pattern(old: str) -> re.Pattern:
    """照原样找；数字两头还连着数字的不算（换「12」不动「112」「12.5」）。"""
    head = r"(?<![\d.])" if old[0].isdigit() else ""
    tail = r"(?!\.?\d)" if old[-1].isdigit() else ""
    return re.compile(head + re.escape(old) + tail)


def _loose(old: str) -> re.Pattern | None:
    chars = _SKIP.sub("", old)
    if len(chars) < 4:  # 太短：放宽了容易换错地方
        return None
    head = r"(?<![\d.])" if chars[0].isdigit() else ""
    tail = r"(?!\.?\d)" if chars[-1].isdigit() else ""
    return re.compile(head + _LOOSE.join(map(re.escape, chars)) + tail)


def _swap(draft: str, old: str, new: str) -> str | None:
    """原稿里每一处 old 都换成 new；找不到是 None。整行删掉的连换行一起去掉，表格不会断开。"""
    for pattern in (_pattern(old), _loose(old)):
        if pattern is None or not pattern.search(draft):
            continue
        if not new:
            draft = re.sub(rf"(?m)^[ \t]*(?:{pattern.pattern})[ \t]*(?:\n|\Z)", "", draft)
        return pattern.sub(lambda m: new, draft)
    return _swap_nearly(draft, old, new)


def _swap_nearly(draft: str, old: str, new: str) -> str | None:
    """抄错一两个字的：找最像的那一段换掉；里面的数字不一样就不是同一处。"""
    if len(old) < NEARLY_FROM or len(old) > len(draft):
        return None
    near = fuzz.partial_ratio_alignment(old, draft, score_cutoff=NEARLY)
    if near is None:
        return None
    spans = [(a, b) for a in range(max(0, near.dest_start - 2), near.dest_start + 3)
             for b in range(near.dest_end - 2, min(len(draft), near.dest_end + 2) + 1) if a < b]
    a, b = min(spans, key=lambda ab: Levenshtein.distance(old, draft[ab[0]:ab[1]]))  # 两头对齐：不多带、不少带一个字
    if re.findall(r"\d+", draft[a:b]) != re.findall(r"\d+", old):
        return None
    return draft[:a] + new + draft[b:]


def _now(draft: str, old: str) -> str:
    """原稿里和它最像的那一行：前一稿整篇换过时，模型还照更早的那稿抄，光说「没有」它会一遍遍猜。"""
    lines = [x.strip() for x in draft.splitlines() if len(x.strip()) >= 4]
    best = max(lines, key=lambda x: fuzz.partial_ratio(old, x), default="")
    if not best or len(old) < NEARLY_FROM or fuzz.partial_ratio(old, best) < ALIKE:  # 太短的容易指错地方
        return ""
    return best[:LINE_SHOWN]


def apply(draft: str, edits: object) -> str:
    """edits：[{old, new}]。对不上的那处跳过（多半已经被前面那处一起换掉了），一处都对不上才退回，说清是哪一处。"""
    if not isinstance(edits, list) or not all(isinstance(e, dict) for e in edits):
        raise Rejected("edits 是一组 {old, new}：old 抄原稿里要换的字，new 写换成什么")
    missed, done = "", 0
    for e in edits:
        old, new = str(e.get("old") or "").strip(), str(e.get("new") or "").strip()
        if not old:
            raise Rejected("edits 里每一处都要写 old：抄原稿里要换的那几个字；要加一句，就抄它前面那句，new 写成「那句 + 新的」")
        got = _swap(draft, old, new)
        if got is None:
            missed = missed or old
            continue
        draft, done = got, done + 1
    if missed and not done:
        now = _now(draft, missed)
        raise Rejected(f"原稿里没有「{missed[:OLD_SHOWN]}」" + (
            f"：原稿后来换过，现在最接近的一行是「{now}」。要改就从这一行里抄 old；已经是对的就写 edits: []" if now
            else "：old 要一字不差地抄原稿，短一点更好对上"))
    return draft
