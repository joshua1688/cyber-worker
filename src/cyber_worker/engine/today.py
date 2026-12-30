"""提示词里的「现在」：几号、星期几、几点，再把这周末、下周末、下周一是几号由程序算好，不让模型自己推。"""
from __future__ import annotations

import datetime

WEEK = "一二三四五六日"


def _md(d: datetime.date) -> str:
    return f"{d.month}月{d.day}日"


def now_line(now: datetime.datetime) -> str:
    """星期一是一周的头一天；今天就是周末时，「这周末」是眼下这两天。"""
    today = now.date()
    monday = today - datetime.timedelta(days=today.weekday())
    days = [monday + datetime.timedelta(days=n) for n in (5, 6, 7, 12, 13)]
    sat, sun, next_monday, next_sat, next_sun = map(_md, days)
    return (f"现在：{now:%Y-%m-%d} 星期{WEEK[today.weekday()]} {now:%H:%M}"
            f"（这周六 {sat}、周日 {sun}；下周一 {next_monday}、下周六 {next_sat}、下周日 {next_sun}）")
