"""一条记录的发布时间：认页面上写的时间（中英文常见写法），换算成具体时间。

只认「这段字本身就是时间」（前后最多带 on / asked / 发布于 这类引导词、后面带 IP 属地 / 来自），
正文里顺口说的「三天前」不算。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

MONTHS = {m: i + 1 for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
LEAD = re.compile(r"^(?:on|at|asked|answered|edited|modified|commented|posted|updated|published|created|"
                  r"发布于|编辑于|发表于|更新于|创建于|回复于|最后回复|最新)\s*[:：]?\s*", re.I)
TAIL = re.compile(r"\s*(?:·|\||,|，)?\s*(?:IP\s*属地.*|来自.*|via .*|edited|已编辑|·.*)$", re.I)
CLOCK = r"(?:\s*(?:at\s*)?(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(am|pm)?)?"
AGO_ZH = re.compile(r"^(\d+)\s*(秒|分钟|分|小时|天|周|个月|月|年)(?:前|之前)?$")
AGO_EN = re.compile(r"^(?:about\s+|an?\s+)?(\d+|an?|one)?\s*(second|sec|minute|min|hour|hr|day|week|wk|month|mo|year|yr)s?"
                    r"(?:\s+ago)?$", re.I)
SHORT_EN = re.compile(r"^(\d+)\s*([smhdwy])$")  # 3h、5d（推特类）
DAY_WORD = re.compile(r"^(刚刚|今天|昨天|前天|just now|today|yesterday)" + CLOCK + "$", re.I)
YMD = re.compile(r"^(\d{4})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})\s*日?(?:\s*[T ]?\s*|\s*星期.\s*)" + CLOCK
                 + r"(?:Z|[+-]\d\d:?\d\d)?$")
MD = re.compile(r"^(\d{1,2})\s*[月/-]\s*(\d{1,2})\s*日?" + CLOCK + "$")
EN_MDY = re.compile(r"^([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?" + r",?" + CLOCK + "$")
EN_DMY = re.compile(r"^(\d{1,2})\s+([A-Za-z]{3,9})\.?(?:,?\s*(\d{4}))?" + r",?" + CLOCK + "$")
WEEK = re.compile(r"^(?:星期|周)([一二三四五六日天])" + CLOCK + "$")
CLOCK_ONLY = re.compile(r"^(?:(上午|下午|晚上|凌晨)\s*)?(\d{1,2}):(\d{2})$")
UNITS = {"秒": "s", "分钟": "m", "分": "m", "小时": "h", "天": "d", "周": "w", "个月": "mo", "月": "mo", "年": "y",
         "second": "s", "sec": "s", "minute": "m", "min": "m", "hour": "h", "hr": "h", "day": "d", "week": "w",
         "wk": "w", "month": "mo", "mo": "mo", "year": "y", "yr": "y", "s": "s", "h": "h", "d": "d", "w": "w",
         "y": "y"}
SPAN = {"s": timedelta(seconds=1), "m": timedelta(minutes=1), "h": timedelta(hours=1), "d": timedelta(days=1),
        "w": timedelta(weeks=1), "mo": timedelta(days=30), "y": timedelta(days=365)}
LONGEST = 48  # 再长就不是一段时间了


def _clock(day: datetime, hh, mm, ss=None, ampm=None) -> datetime:
    if hh is None:
        return day.replace(hour=0, minute=0, second=0, microsecond=0)
    h = int(hh)
    if ampm and ampm.lower() == "pm" and h < 12:
        h += 12
    if ampm and ampm.lower() == "am" and h == 12:
        h = 0
    return day.replace(hour=h % 24, minute=int(mm), second=int(ss or 0), microsecond=0)


def _year_for(month: int, day: int, now: datetime) -> int:
    """没写年：不会是将来，就是今年，否则去年。"""
    try:
        return now.year if datetime(now.year, month, day) <= now + timedelta(days=1) else now.year - 1
    except ValueError:
        return now.year


def strip(text: str) -> str:
    t = " ".join((text or "").split())
    t = LEAD.sub("", t)
    t = TAIL.sub("", t)
    return t.strip(" ·,，")


def parse(text: str, now: datetime | None = None) -> datetime | None:
    """这段字是一个时间 → 换算成的具体时间；不是 → None。"""
    now = now or datetime.now()
    if not text or len(text) > LONGEST:
        return None
    t = strip(text)
    if not t:
        return None
    try:
        return _parse(t, now)
    except ValueError:
        return None


def _parse(t: str, now: datetime) -> datetime | None:
    if m := AGO_ZH.match(t):
        if m.group(2) in ("分", "月") and not t.endswith("前"):
            return None  # 「3分」「12月」单独不算
        return now - int(m.group(1)) * SPAN[UNITS[m.group(2)]]
    if m := AGO_EN.match(t):
        if not re.search(r"ago$", t, re.I) and m.group(1) is None:
            return None
        n = m.group(1)
        k = 1 if n is None or n.lower() in ("a", "an", "one") else int(n)
        return now - k * SPAN[UNITS[m.group(2).lower()]]
    if m := SHORT_EN.match(t):
        return now - int(m.group(1)) * SPAN[UNITS[m.group(2)]]
    if m := DAY_WORD.match(t):
        back = {"刚刚": 0, "今天": 0, "昨天": 1, "前天": 2, "just now": 0, "today": 0, "yesterday": 1}[m.group(1).lower()]
        if m.group(1).lower() in ("刚刚", "just now"):
            return now
        return _clock(now - timedelta(days=back), *m.groups()[1:5])
    if m := YMD.match(t):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return _clock(datetime(y, mo, d), *m.groups()[3:7])
    if m := MD.match(t):
        mo, d = int(m.group(1)), int(m.group(2))
        if not (1 <= mo <= 12 and 1 <= d <= 31):
            return None
        return _clock(datetime(_year_for(mo, d, now), mo, d), *m.groups()[2:6])
    for rx, order in ((EN_MDY, "md"), (EN_DMY, "dm")):
        if m := rx.match(t):
            first, second, year_text = m.group(1), m.group(2), m.group(3)
            name, day_text = (first, second) if order == "md" else (second, first)
            month = MONTHS.get(name[:3].lower())
            if month is None:
                return None
            day = int(day_text)
            year = int(year_text) if year_text else _year_for(month, day, now)
            return _clock(datetime(year, month, day), *m.groups()[3:7])
    if m := WEEK.match(t):
        want = "一二三四五六日".find(m.group(1).replace("天", "日"))
        back = (now.weekday() - want) % 7
        return _clock(now - timedelta(days=back), *m.groups()[1:5])
    if m := CLOCK_ONLY.match(t):
        h = int(m.group(2))
        if m.group(1) in ("下午", "晚上") and h < 12:
            h += 12
        if h > 23 or int(m.group(3)) > 59:
            return None
        at = now.replace(hour=h, minute=int(m.group(3)), second=0, microsecond=0)
        return at - timedelta(days=1) if at > now + timedelta(minutes=5) else at  # 比现在晚：昨天的
    return None


def iso(at: datetime | None) -> str:
    return at.isoformat(timespec="minutes") if at else ""
