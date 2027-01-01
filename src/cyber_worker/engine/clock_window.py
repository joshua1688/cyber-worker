"""要找的是一天里的哪一段（time-window query）：「早上 6 点到 9 点」「9 点前到」「晚上」→ 从第几分钟到第几分钟。

车次、航班、赛程、节目单、营业时间都写成「07:06」，和「早上 7 点」字面上对不上，按字挑段落会漏掉。"""
from __future__ import annotations

import re

PARTS = {"凌晨": (0, 6), "清晨": (5, 9), "早上": (5, 10), "早晨": (5, 10), "上午": (6, 12), "中午": (11, 14),
         "下午": (12, 18), "傍晚": (17, 20), "晚上": (18, 24), "夜里": (20, 24)}
_LATE = ("下午", "傍晚", "晚上", "夜里")
_PART = "|".join(PARTS)
_AT = rf"(?:({_PART})\s*)?(?<!\d)([01]?\d|2[0-4])(?:[:：]([0-5]\d)|\s*点(半)?)"
_RANGE = re.compile(rf"{_AT}\s*(?:到|至|[-–—~～])\s*{_AT}(?!\d)")
_BEFORE = re.compile(rf"{_AT}\s*(?:之前|以前|前)")
_AFTER = re.compile(rf"{_AT}\s*(?:之后|以后|后)")
CLOCK = re.compile(r"(?<![\d:：.])([01]?\d|2[0-3])[:：]([0-5]\d)(?![\d:：])")
BEFORE = 180  # 只说了「9 点前」：往前看三个小时，再早的多半不是他要的


def _minutes(part: str | None, hour: str, minute: str | None, half: str | None) -> int:
    h = int(hour) + (12 if part in _LATE and int(hour) < 12 else 0)
    return h * 60 + (int(minute) if minute else 30 if half else 0)


def window(want: str) -> tuple[int, int] | None:
    """没说时段、说了不止一段的是 None。"""
    if m := _RANGE.search(want):
        a, b = _minutes(*m.groups()[:4]), _minutes(m[5] or m[1], *m.groups()[5:])
        if a < b:
            return a, b
    if m := _BEFORE.search(want):
        end = _minutes(*m.groups())
        return max(0, end - BEFORE), end
    if m := _AFTER.search(want):
        start = _minutes(*m.groups())
        return start, min(24 * 60, start + BEFORE)
    said = set(re.findall(_PART, want))
    if len(said) != 1:
        return None
    a, b = PARTS[said.pop()]
    return a * 60, b * 60


def inside(text: str, span: tuple[int, int]) -> int:
    """这段字里有几个钟点落在那一段里。"""
    return sum(span[0] <= int(h) * 60 + int(m) <= span[1] for h, m in CLOCK.findall(text))
