"""作息当免打扰时段（quiet hours）用：不在线的钟点不自动往外发，等到下一个在线的钟点。

人格里存着工作日（work）、周末（rest）各有哪几个整点在线；改了作息，这里马上跟着变。"""

from __future__ import annotations

import datetime

DAYS_AHEAD = 8  # 往后找这么多天：一周里总会遇到一个工作日和一个周末


def _hours(persona: dict, day: datetime.date) -> set[int] | None:
    got = persona.get("rest" if day.weekday() >= 5 else "work")
    return {int(h) for h in got} if isinstance(got, list) else None


def next_online(persona: dict | None, at: datetime.datetime) -> datetime.datetime | None:
    """at 在线就原样返回；不在线返回下一个在线整点。没设过作息不限制；整个星期都不在线返回 None。"""
    persona = persona or {}
    today = _hours(persona, at.date())
    if today is None or at.hour in today:
        return at
    hour = at.replace(minute=0, second=0, microsecond=0)
    for n in range(1, DAYS_AHEAD * 24):
        t = hour + datetime.timedelta(hours=n)
        hours = _hours(persona, t.date())
        if hours is None or t.hour in hours:
            return t
    return None


def day_word(at: datetime.datetime, now: datetime.datetime) -> str:
    """「07:05」；不是今天的带上哪天：「明天 07:05」「12月26日 07:05」。"""
    days = (at.date() - now.date()).days
    head = "" if days == 0 else "明天 " if days == 1 else f"{at.month}月{at.day}日 "
    return f"{head}{at:%H:%M}"
