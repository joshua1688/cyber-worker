"""按时间定读到哪：读出每一条的时间（各家写法不一样：「3分钟前」「2小时前」「1天前」「昨天 18:20」「星期二」
「12月1日」「2026-12-01」），比要的时间早的第一条就是结尾。和写字的边界标记（marker）一样用：有 search 和 pattern。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

WEEKDAYS = "一二三四五六日天"
ATTACHED = re.compile(r"（配图：[^）]*）")  # 程序在一条后面补写的配图编号：里面的日期不是这一条的时间
NEAR = 24  # 时间写在一行开头或结尾、或者这一行不长（字数）才认：正文里说的「三天前」不算
AGO = re.compile(r"(\d+)\s*(秒|分钟|小时|天|周|个月|月|年)前")
YMD = re.compile(r"(\d{4})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})")
MD = re.compile(r"(?<!\d)(\d{1,2})\s*[月/-]\s*(\d{1,2})\s*日?(?![\d:])")
WEEK = re.compile(r"(?:星期|周)([一二三四五六日天])")
DAYS_BACK = {"刚刚": 0, "今天": 0, "昨天": 1, "前天": 2}
UNIT = {"秒": timedelta(seconds=1), "分钟": timedelta(minutes=1), "小时": timedelta(hours=1), "天": timedelta(days=1),
        "周": timedelta(weeks=1), "个月": timedelta(days=30), "月": timedelta(days=30), "年": timedelta(days=365)}


def _day(now: datetime, back: int) -> datetime:
    return (now - timedelta(days=back)).replace(hour=0, minute=0, second=0, microsecond=0)


def time_of(text: str, now: datetime) -> datetime | None:
    """一行里写的是什么时候（只认像时间标签的：在一行开头、结尾，或者这一行很短）。认不出是 None。"""
    line = text.strip()
    for found in (AGO.search(line), YMD.search(line), MD.search(line), WEEK.search(line),
                  *(re.search(w, line) for w in DAYS_BACK)):
        if found is None:
            continue
        if len(line) > NEAR and found.start() > 2 and found.end() < len(line) - 2:
            continue  # 正文中间说的时间
        word = found.group(0)
        if found.re is AGO:
            return now - int(found.group(1)) * UNIT[found.group(2)]
        if found.re is YMD:
            try:
                return datetime(int(found.group(1)), int(found.group(2)), int(found.group(3)))
            except ValueError:
                continue
        if found.re is MD:
            try:
                day = datetime(now.year, int(found.group(1)), int(found.group(2)))
            except ValueError:
                continue
            return day if day <= now else day.replace(year=now.year - 1)  # 没写年份、又比今天晚：是去年的
        if found.re is WEEK:
            want = WEEKDAYS.index(found.group(1)) % 7 if found.group(1) not in "日天" else 6
            return _day(now, (now.weekday() - want) % 7 or 7)  # 写星期几的是这一周以内、今天以前的
        return _day(now, DAYS_BACK[word])
    return None


def cutoff_of(spec: str, now: datetime) -> datetime | None:
    """要从什么时候读起：「今天」「昨天」「3天」（三天内）「一周」「本周」「12月1日」「2026-12-01」。认不出是 None。"""
    s = spec.strip().replace("以来", "").replace("以内", "").replace("内", "")
    if s in DAYS_BACK:
        return _day(now, DAYS_BACK[s])
    if s in ("本周", "这周", "这一周"):
        return _day(now, now.weekday())
    if s in ("本月", "这个月"):
        return _day(now, now.day - 1)
    m = re.fullmatch(r"(?:最近|近)?\s*(\d+|[一二两三四五六七八九十])\s*(天|周|个月|小时)", s)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else "一二三四五六七八九十".index(m.group(1).replace("两", "二")) + 1
        span = {"天": timedelta(days=n), "周": timedelta(weeks=n), "个月": timedelta(days=30 * n),
                "小时": timedelta(hours=n)}[m.group(2)]
        return now - span
    when = time_of(s, now)
    return when.replace(hour=0, minute=0, second=0, microsecond=0) if when is not None else None


class OlderThan:
    """结尾标记：比 cutoff 早的那一条。和正则一样有 search（一段字里任一行比它早就算）和 pattern（说给模型听）。"""

    last = True  # 当开头用时（往上读聊天记录）：最后一条比它早的之后才是要的

    def __init__(self, cutoff: datetime, spec: str, now: datetime) -> None:
        self.cutoff, self.now, self.pattern = cutoff, now, f"比「{spec}」早的"

    def search(self, text: str) -> bool:
        return any((t := time_of(ATTACHED.sub("", line), self.now)) is not None and t < self.cutoff
                   for line in text.splitlines())


class AnyOf:
    """几个结尾标记任一个出现就算（「读到张三，或者到了昨天」）。"""

    def __init__(self, *marks) -> None:
        self.marks = [m for m in marks if m is not None]
        self.last = any(getattr(m, "last", False) for m in self.marks)
        self.pattern = "、或".join(m.pattern for m in self.marks)

    def search(self, text: str) -> bool:
        return any(m.search(text) for m in self.marks)


def end_marker(to, since: str, now: datetime | None = None):
    """结尾：写字的标记 to、时间 since（「今天」= 读到比今天早的就停）任一个先出现。since 认不出就只按 to。"""
    now = now or datetime.now()
    cutoff = cutoff_of(since, now) if since.strip() else None
    older = OlderThan(cutoff, since.strip(), now) if cutoff is not None else None
    if older is None:
        return to
    return older if to is None else AnyOf(to, older)
