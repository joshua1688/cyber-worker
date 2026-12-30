"""周期性使用习惯识别（routine detection）：同一个要求在好几个不同的日子做过，才值得提议以后自动做。

只数事实（哪几天、一般几点）；这件事适不适合定时由模型按意思判断。"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from statistics import median

DAYS_MIN = 3        # 至少在这么多个不同的日子做过
WINDOW_DAYS = 14    # 只看最近两周：早就不做的不算习惯
SAME = 0.85         # 说法像到这个程度算同一个要求（「科技新闻」「体育新闻」不是同一个）
KEY_MIN = 4         # 太短的话（「继续」「它呢」）离了上下文不知道在说什么
HOUR_SPREAD = 2.0   # 各次离中间那个钟点不超过这么多小时，才说得出「一般几点」


def routine_key(text: str) -> str:
    return re.sub(r"[\d\W_]+", "", text).casefold()


def similar(a: str, b: str) -> bool:
    x, y = routine_key(a), routine_key(b)
    return bool(x and y) and (x == y or difflib.SequenceMatcher(None, x, y).ratio() >= SAME)


def describe(text: str, done: Iterable[tuple[datetime, str]], now: datetime) -> str:
    """这个要求是不是常做的。是就返回一句事实给模型看，不是返回空。done：做成过的（什么时候, 说的话）。"""
    if len(routine_key(text)) < KEY_MIN:
        return ""
    since = now - timedelta(days=WINDOW_DAYS)
    times = [now, *(at for at, said in done if since <= at <= now and similar(text, said))]
    days = sorted({t.date() for t in times})
    if len(days) < DAYS_MIN:
        return ""
    hours = [t.hour + t.minute / 60 for t in times]
    usual = median(hours)
    at = f"，一般在 {round(usual) % 24} 点左右" if all(abs(h - usual) <= HOUR_SPREAD for h in hours) else ""
    return f"最近两周有 {len(days)} 个不同的日子让助手做过这件事{at}"
