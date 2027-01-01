"""放假和请假的日子由程序算（working-day calendar）：读到官方的放假通知，照原文得出哪天放假、哪天补班，
再算请几天能连休几天；回答里的天数、日期照这份日历核对。

节日的名字、日期都从原文里读，不写死在这里。"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

MARK = "程序按放假通知算好的"
LEAVE_MAX = 5     # 最多算到请几天
REACH = 16        # 假期两头各往外看多少天
_DAY = timedelta(days=1)
_WEEK = "一二三四五六日"

ASKS = re.compile(r"拼假|请假|年假|连休|调休|补班|放假|假期安排|节假日|工作日")
_YEAR = re.compile(r"(20\d\d)\s*年\s*(?:部分)?\s*(?:节假日|放假|[^，。；\d]{0,30}放假调休)")
_ITEM = re.compile(r"(?:^|[\n。；])\s*(?:[（(]?[一二三四五六七八九十\d]+[）)、.．]\s*)?"
                   r"([\u4e00-\u9fff]{2,4}(?:[、和][\u4e00-\u9fff]{2,4})?)\s*[：:]\s*(?=(?:20\d\d\s*年\s*)?\d{1,2}\s*月)([^\n]+)")
_NOTE = r"(?:\s*[（(][^（()）]*[)）])?"
_DATE = r"(?:(20\d\d)\s*年\s*)?(?:(\d{1,2})\s*月\s*)?(\d{1,2})\s*[日号]"
_SPAN = re.compile(rf"{_DATE}{_NOTE}(?:\s*(?:至|到|[-–—~～])\s*{_DATE}{_NOTE})?")


@dataclass(frozen=True)
class Holiday:
    name: str
    start: date
    end: date
    workdays: tuple[date, ...] = ()  # 为它补班的那几天

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


@dataclass(frozen=True)
class Break:
    start: date
    end: date
    leave: tuple[date, ...]  # 要请假的那几天

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


def _date(year: int, month: int, parts: Sequence[str | None]) -> date | None:
    y, m, d = parts
    try:
        return date(int(y or year), int(m or month), int(d or 0))
    except ValueError:
        return None


def _spans(text: str, year: int) -> list[tuple[date, date]]:
    """一句话里写的日期、起止；没写年、月的接着前面那个。"""
    out, month = [], 0
    for m in _SPAN.finditer(text):
        first = _date(year, month, m.groups()[:3])
        if first is None:
            continue
        last = _date(first.year, first.month, m.groups()[3:]) if m[6] else first
        if last is None:
            continue
        if last < first:  # 跨年的：12 月 30 日至 1 月 1 日
            last = last.replace(year=last.year + 1)
        month = last.month
        out.append((first, last))
    return out


def read(text: str) -> list[Holiday]:
    """放假通知里的每个假期；不是通知、没写是哪一年的，是空的。"""
    anchors = list(_YEAR.finditer(text))
    out: dict[tuple[str, date], Holiday] = {}
    for i, a in enumerate(anchors):
        part = text[a.start():anchors[i + 1].start() if i + 1 < len(anchors) else len(text)]
        for m in _ITEM.finditer(part):
            off: list[tuple[date, date]] = []
            work: list[date] = []
            for sentence in re.split(r"[。；;]", m[2]):
                spans = _spans(sentence, int(a[1]))
                if "上班" in sentence or "补班" in sentence:
                    work += [first for first, _ in spans]
                elif spans and "放假" in sentence and not off:
                    off = spans[:1]
            if off and (off[0][1] - off[0][0]).days < REACH:
                h = Holiday(m[1], *off[0], tuple(work))
                out[h.name, h.start] = h
    return sorted(out.values(), key=lambda h: h.start)


class Calendar:
    """哪天休息、哪天上班：周末加放假，减去补班。"""

    def __init__(self, holidays: Iterable[Holiday]):
        self.holidays = list(holidays)
        self.workdays = {d for h in self.holidays for d in h.workdays}  # 本来是周末、要上班的
        self._off = {h.start + _DAY * i for h in self.holidays for i in range(h.days)}

    def off(self, d: date) -> bool:
        return d not in self.workdays and (d in self._off or d.weekday() >= 5)

    def breaks(self, h: Holiday, leave: int, makeup: bool = False, since: date = date.min) -> list[Break]:
        """连着这个假期请 leave 天，最长能连休的那几种请法。
        makeup：补班日也请假。since：要请的日子早于这天的不算，已经过去了请不了。"""
        found: list[Break] = []
        for left in range(REACH):
            first = h.start - _DAY * left
            if first in self.workdays and not makeup:
                break
            for right in range(REACH):
                last = h.end + _DAY * right
                if last in self.workdays and not makeup:
                    break
                days = [first + _DAY * i for i in range((last - first).days + 1)]
                asked = tuple(d for d in days if not self.off(d))
                if len(asked) > leave:
                    break
                if len(asked) == leave and all(d >= since for d in asked):
                    found.append(Break(first, last, asked))
        most = max((b.days for b in found), default=0)
        return [b for b in found if b.days == most]


def _said(d: date) -> str:
    return f"{d.month}月{d.day}日（周{_WEEK[d.weekday()]}）"


def table(holidays: Sequence[Holiday], today: date) -> str:
    """往后每个假期：放几天、哪天补班、请几天能连休几天。写到时照抄。"""
    coming = [h for h in holidays if h.end >= today]
    if not coming:
        return ""
    calendar, lines = Calendar(holidays), []
    for h in coming:
        rows = [f"{h.start.year}年{h.name}：{_said(h.start)}至{_said(h.end)}放假 {h.days} 天，"
                + (f"{'、'.join(map(_said, h.workdays))}补班" if h.workdays else "不用补班")]
        had = 0
        for n in range(LEAVE_MAX + 1):
            best = calendar.breaks(h, n, since=today)[:2]
            most, before = (best[0].days if best else 0), had
            more = calendar.breaks(h, n, makeup=True, since=today)[:1] if n else []
            if more and more[0].days > max(most, before) + 1:  # 补班日也请，多出一整个周末
                best, most = more, more[0].days
            had = max(had, most)
            if n > 1 and most <= before + 1:  # 多请一天只多休一天
                continue
            for b in best:
                if not n and b.days == h.days:
                    continue
                rows.append((f"请 {n} 天（{'、'.join(map(_said, b.leave))}"
                             + ("，连补班日也请" if calendar.workdays & set(b.leave) else "") + "）" if n else "不请假，连上周末")
                            + f"：{_said(b.start)}至{_said(b.end)}连休 {b.days} 天")
        lines.append("\n  ".join(rows))
    return f"{MARK}（天数和日期照抄，不要自己数；没列的是多请一天只多休一天）：\n" + "\n".join(lines)


def from_pages(texts: Iterable[str], today: date) -> str:
    """几页里写得最全的那份放假通知，算成日子表；都不是通知就是空的。"""
    return table(max((read(t) for t in texts), key=len, default=[]), today)


_CN = {c: i for i, c in enumerate("一二三四五六七八九十", 1)} | {"两": 2}
_N = r"\**\s*(\d{1,2}|[一二两三四五六七八九十])\s*天"
_LEAVE = re.compile(rf"请(?:假)?\s*{_N}")
_REST = re.compile(rf"(?:连休|能休|可休|休息?|变成?|换来?|得)\s*{_N}")
_RESTING = re.compile(rf"(?:连休|能休|可休)[^\n，。；|]{{0,14}}?(?P<span>{_DATE}{_NOTE}\s*(?:至|到|[-–—~～])\s*{_DATE})")
_SPAN_FIRST = re.compile(rf"(?P<span>{_DATE}{_NOTE}\s*(?:至|到|[-–—~～])\s*{_DATE})"
                         rf"(?={_NOTE}[\s，,：:=→*]{{0,8}}(?:连休|能休|可休))")
_MORE = re.compile(r"再(?:多)?|多\s*$|如果|要是")  # 「再多请 1 天」接着前面的算，不单独核对


def _count(said: str) -> int:
    return int(said) if said.isdigit() else _CN[said]


def wrong(answer: str, holidays: Sequence[Holiday]) -> list[str]:
    """回答里算错的请假和连休：说的天数比真能连休的还多，或者把补班的日子也算成休息。"""
    if not holidays:
        return []
    calendar, out = Calendar(holidays), []
    years = sorted({h.start.year for h in holidays}, reverse=True)  # 没写年份的先当成后面那一年，说错在哪也照那年的星期
    most: dict[tuple[str, int], int] = {}
    for h in holidays:
        for n in range(1, LEAVE_MAX + 1):
            most[h.name, n] = max([most.get((h.name, n), 0), *(b.days for b in calendar.breaks(h, n, makeup=True)[:1])])
    names = {h.name for h in holidays}
    topic, asked = "", 0  # 正在说哪个假期、请几天
    for line in answer.split("\n"):
        here = [n for n in names if n in line or n.removesuffix("节") in line]
        if len(here) == 1:
            topic = here[0]
        elif len(here) > 1 or line.lstrip().startswith("#"):
            topic = ""
        leave = [(m.end(), _count(m[1])) for m in _LEAVE.finditer(line) if not _MORE.search(line[:m.start()])]
        if leave or line.lstrip().startswith("#") or _MORE.search(line):
            asked = leave[0][1] if leave else 0
        for i, (at, n) in enumerate(leave):
            rest = _REST.search(line, at, leave[i + 1][0] if i + 1 < len(leave) else len(line))
            if not rest or not 1 <= n <= LEAVE_MAX or len(here) > 1:
                continue
            top = most.get((topic, n), 0) if topic else max((v for (_, k), v in most.items() if k == n), default=0)
            if top and _count(rest[1]) > top:
                out.append(f"{topic}请 {n} 天最多连休 {top} 天，不是 {_count(rest[1])} 天")
        for m in (*_RESTING.finditer(line), *_SPAN_FIRST.finditer(line)):
            n = next((k for at, k in reversed(leave) if at <= m.start()), asked)
            tries = [_misread(calendar, *span, n) for y in years for span in _spans(m["span"], y)[:1]]
            if tries and re.match(r"12\s*月", m["span"]):  # 从上一年年底休过来的
                tries += [_misread(calendar, *span, n) for y in years for span in _spans(m["span"], y - 1)[:1]]
            told = re.search(_N, m[0][:m.start("span") - m.start()]) or re.match(
                rf"{_NOTE}[\s，,：:=→*]*(?:共|连休|能休|可休)?\s*{_N}", line[m.end():])
            size = [(b - a).days + 1 for y in years for a, b in _spans(m["span"], y)[:1]]
            if told and size and _count(told[1]) not in size:
                out.append(f"{m['span']}是 {size[0]} 天，不是 {_count(told[1])} 天")
            if tries and all(tries):  # 没写年份的：哪一年都对不上才算错
                out.append(tries[0])
    return list(dict.fromkeys(out))


def _misread(calendar: Calendar, first: date, last: date, leave: int) -> str:
    """说从哪天休到哪天，中间却有要上班的日子没请假；没问题是空的。leave 是 0：没说请几天，只看补班日。"""
    days = [first + _DAY * i for i in range((last - first).days + 1)]
    work = [d for d in days if not calendar.off(d)]
    if len(work) <= leave:  # 补班日请了假也算休
        return ""
    if late := [d for d in days if d in calendar.workdays]:
        return f"{_said(late[0])}要补班，不能算进连休"
    if leave:
        return f"{_said(first)}至{_said(last)}里要上班的有 {len(work)} 天（{'、'.join(map(_said, work))}），只请 {leave} 天休不到"
    return ""
