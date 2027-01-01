"""提示词里的「现在」：几号、星期几、几点，再把这周末、下周末、下周一是几号由程序算好，不让模型自己推。
话里说到星期几、要排日子的，再给那几个月的日历。"""
from __future__ import annotations

import datetime
import re
from contextlib import suppress

WEEK = "一二三四五六日"
DAY_TALK = re.compile(r"(?:周|星期|礼拜)[一二三四五六日天末]|工作日|哪一?天|几号|排班|日程|隔天|双休|单休")
_MONTH = re.compile(r"(?<![\d.])(1[0-2]|[1-9])\s*月(?!亮|饼|子)")
MONTHS_MAX = 3
LATE = 20  # 过了几号，没说哪个月的把下个月也给上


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


_AHEAD = {"大后天": 3, "明天": 1, "明早": 1, "明晚": 1, "后天": 2}
_SAID = re.compile(r"大后天|明[天早晚]|后天|(?P<weeks>下+|这|本)个?(?:周|星期|礼拜)(?P<day>[一二三四五六日天末])")


_DATE = re.compile(r"(?<![\d年./-])(?<!年 )(1[0-2]|0?[1-9])\s*月\s*(3[01]|[12]\d|0?[1-9])\s*[号日]")
NEAR = 150  # 离今天这么多天以内，才说得准是哪一年的


def _other_year(m: re.Match, today: datetime.date) -> datetime.date | None:
    """没写年份的「1 月 5 号」，离今天最近的那个不在今年：是哪天。"""
    days = []
    for year in (today.year - 1, today.year, today.year + 1):
        with suppress(ValueError):  # 2 月 29 日不是年年有
            days.append(datetime.date(year, int(m[1]), int(m[2])))
    best = min(days, key=lambda d: abs((d - today).days), default=None)
    return best if best and best.year != today.year and abs((best - today).days) <= NEAR else None


_SINCE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*[.年/-]\s*(1[0-2]|0?[1-9])(?!\d)\s*月?"
                    r"(?:\s*[-–—~～至到]+\s*(?:现在|今)|[^，。；\n]{0,4}?(?:开始|起|出生|生|入职|参加工作|上班))")


def _elapsed(m: re.Match, today: datetime.date) -> str:
    """「2021.7–现在」「1977 年 5 月生」到今天几年几个月；还没到的是空的。"""
    months = (today.year - int(m[1])) * 12 + today.month - int(m[2])
    years, rest = divmod(max(months, 0), 12)
    return "".join((f" {years} 年" if years else "", f" {rest} 个月" if rest else "")).strip()


def said_days(text: str, now: datetime.datetime) -> str:
    """用户话里的「下周末」「后天」是几月几号，「2021.7–现在」是几年几个月；没说到是空的。"""
    today = now.date()
    monday, out = today - datetime.timedelta(days=today.weekday()), {}
    for m in _SAID.finditer(text):
        if m[0] in _AHEAD:
            days = [today + datetime.timedelta(days=_AHEAD[m[0]])]
        else:
            start = monday + datetime.timedelta(days=7 * m["weeks"].count("下"))
            at = [5, 6] if m["day"] == "末" else [WEEK.index(m["day"].replace("天", "日"))]
            days = [start + datetime.timedelta(days=n) for n in at]
        out[m[0]] = "、".join(f"{_md(d)}（周{WEEK[d.weekday()]}）" for d in days)
    for m in _DATE.finditer(text):
        if d := _other_year(m, today):
            out[m[0]] = f"{d.year}年{_md(d)}（周{WEEK[d.weekday()]}）"
    for m in _SINCE.finditer(text):
        if long := _elapsed(m, today):
            out[f"{m[1]}年{int(m[2])}月到今天"] = long
    return "用户话里的日子已经算好，照这个办：" + "；".join(f"{k} = {v}" for k, v in out.items()) if out else ""


def _months(text: str, today: datetime.date) -> list[tuple[int, int]]:
    """话里说的是哪几个月（没写年份：还没过完的这个月起，往后最近的那个）；没说就是眼下。"""
    ahead = [(today.year + (today.month - 1 + n) // 12, (today.month - 1 + n) % 12 + 1) for n in range(12)]
    said = {int(m) for m in _MONTH.findall(text)}
    if "下个月" in text or "下月" in text:
        said.add(ahead[1][1])
    if not said:
        return ahead[:2 if today.day > LATE else 1]
    return [x for x in ahead if x[1] in said][:MONTHS_MAX]


def calendar(text: str, now: datetime.datetime) -> str:
    """话里说到星期几、要挑日子：那几个月每个星期几是几号。别的话是空的。"""
    if not DAY_TALK.search(text):
        return ""
    out = []
    for year, month in _months(text, now.date()):
        first = datetime.date(year, month, 1)
        days: list[list[str]] = [[] for _ in WEEK]
        while first.month == month:
            days[first.weekday()].append(str(first.day))
            first += datetime.timedelta(days=1)
        out.append(f"{year}年{month}月：" + "；".join(f"周{w} {'、'.join(d)}" for w, d in zip(WEEK, days, strict=True)))
    return "日历（挑日子、推星期照它来，一个一个对，别漏）：" + "\n".join(out)


_DATED = re.compile(r"(?<!\d)(?:(?P<y>20\d{2})\s*年\s*)?(?P<m>1[0-2]|0?[1-9])\s*月\s*(?P<d>3[01]|[12]\d|0?[1-9])\s*[日号]"
                    r"|(?<!\d)(?P<y2>20\d{2})[./-](?P<m2>\d{1,2})[./-](?P<d2>\d{1,2})(?!\d)")
_THEN = re.compile(r"大后天|明[天早晚]|后天|(?P<weeks>下+|这|本)?个?(?:周|星期|礼拜)(?P<day>[一二三四五六日天])(?!到|至|[-~—、])")
_WITH_DATE = re.compile(r"\d\s*[日号]?\s*[（(，,]?\s*(?:周|星期|礼拜)[一二三四五六日天]")  # 旁边就写着几号的，不用算
RECENT = 60      # 离今天这么多天以内的才算：更早的多半是合同、活动自己的日子
HEAD = 60        # 日期写在最开头这么多字里，才是这份东西自己的日期
WRITTEN_MAX = 8  # 太多就是课表、排班，不是相对着哪天说的


def written_days(text: str, today: datetime.date) -> str:
    """文件开头写着是哪天的（周会记录、通知），里面的「周四」「明天」从那天算起，不从今天算；没有、或就是今天写的是空的。"""
    m = _DATED.search(text[:HEAD])
    if m is None:
        return ""
    year, month, date = m["y"] or m["y2"], int(m["m"] or m["m2"]), int(m["d"] or m["d2"])
    days = []
    for y in [int(year)] if year else [today.year - 1, today.year]:
        with suppress(ValueError):
            days.append(datetime.date(y, month, date))
    day = max((d for d in days if 0 <= (today - d).days <= RECENT), default=None)
    if day is None or day == today:
        return ""
    out = {}
    for w in _THEN.finditer(_WITH_DATE.sub("", text)):
        if w[0] in _AHEAD:
            then = day + datetime.timedelta(days=_AHEAD[w[0]])
        else:
            at = WEEK.index(w["day"].replace("天", "日"))
            then = day + datetime.timedelta(days=(at - day.weekday()) % 7)
            if w["weeks"]:
                then = day + datetime.timedelta(days=at - day.weekday() + 7 * w["weeks"].count("下"))
        out[w[0]] = f"{_md(then)}（周{WEEK[then.weekday()]}）"
    if not out or len(out) > WRITTEN_MAX:
        return ""
    return (f"（这份是 {day.year}年{_md(day)}（周{WEEK[day.weekday()]}）写的，里面说的日子从那天算起："
            + "；".join(f"{k} = {v}" for k, v in out.items()) + "）")
