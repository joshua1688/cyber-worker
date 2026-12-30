"""按时间定读到哪：读出每一条的时间（各家写法不一样：「3分钟前」「2小时前」「1天前」「昨天 18:20」「星期二」
「12月1日」「2026-12-01」），比要的时间早的第一条就是结尾。和写字的边界标记（marker）一样用：有 search 和 pattern。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from itertools import pairwise

from cyber_worker.automation.agent.state import said

WEEKDAYS = "一二三四五六日天"
ATTACHED = re.compile(r"（配图：[^）]*）")  # 程序在一条后面补写的配图编号：里面的日期不是这一条的时间
NEAR = 24  # 时间写在一行开头或结尾、或者这一行不长（字数）才认：正文里说的「三天前」不算
AGO = re.compile(r"(\d+)\s*(秒|分钟|小时|天|周|个月|月|年)前")
YMD = re.compile(r"(\d{4})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})")
MD = re.compile(r"(?<!\d)(\d{1,2})\s*[月/-]\s*(\d{1,2})\s*日?(?![\d:])")
WEEK = re.compile(r"(?:星期|周)([一二三四五六日天])")
CLOCK = r"(?:凌晨|早上|上午|中午|下午|傍晚|晚上|AM|PM)?\s*\d{1,2}[:：]\d{2}(?:[:：]\d{2})?\s*(?:AM|PM)?"
DAY = (r"(?:今天|昨天|前天|(?:星期|周)[一二三四五六日天]|(?:\d{4}\s*[年/.-]\s*)?\d{1,2}\s*[月/-]\s*\d{1,2}\s*日?"
       r"|\d{4}\s*[年/.-]\s*\d{1,2}\s*[月/.-]\s*\d{1,2}\s*日?)")
LABEL = re.compile(rf"(?:{DAY}\s*(?:(?:星期|周)[一二三四五六日天])?\s*(?:{CLOCK})?|{CLOCK})", re.I)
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


NO_DAY = "没看清是哪天"


def is_label(text: str) -> bool:
    """整行就是一个时间：聊天里隔一阵标一次的时间标签（「昨天 23:10」「星期二 09:30」「12/15 18:02」「16:36」）。"""
    return LABEL.fullmatch(text.strip()) is not None


def _divides(line: str) -> bool:
    """单独占一行的时间标签。光写「周三」两个字的多半是有人回了句话：聊天软件写「星期三」，或者带钟点。"""
    return is_label(line) and not re.fullmatch(r"周[一二三四五六日天]", line.strip())


def label_time(text: str, now: datetime) -> datetime | None:
    """时间标签写的是哪天几点（只写钟点的是今天）。"""
    if not is_label(text):
        return None
    day = time_of(text, now) or _day(now, 0)
    clock = re.search(r"(\d{1,2})[:：](\d{2})", text)
    if clock is None:
        return day
    hour = int(clock.group(1)) % 24
    if hour < 12 and re.search(r"下午|傍晚|晚上|PM", text, re.I):
        hour += 12
    return day.replace(hour=hour, minute=int(clock.group(2)) % 60)


def label_order(lines: list[str], now: datetime | None = None) -> int:
    """时间标签从上往下越来越新（1）还是越来越旧（-1），看不出是 0。「星期六」「昨天」都先换算成哪天几点再比。"""
    now = now or datetime.now()
    times = [t for x in lines if (t := label_time(x, now)) is not None]
    steps = [b - a for a, b in pairwise(times) if b != a]
    up = sum(x > timedelta(0) for x in steps)
    return 1 if up > len(steps) - up else -1 if up < len(steps) - up else 0


def undecided(lines: list[str], cutoff_mark) -> bool:
    """往下按时间读，刚碰到比要的早的标签，可它前面一个要的都没有、也还看不出哪头新：先别当成读完了。
    （聊天旧的在上：第一眼就是旧的，要的在下面。）"""
    labels = [x for x in lines if is_label(x)]
    return bool(labels) and label_order(lines) == 0 and cutoff_mark.search(labels[0])


def dated(text: str, now: datetime | None = None) -> str:
    """时间标签后面补上它没写的日期、星期：「星期六 20:56（12月12日）」「昨天 12:23（12月16日 星期三）」
    「12/11 15:12（星期五）」。只写钟点的就是今天；比现在还晚就不可能是今天：日期那半没认出来。不是标签的原样。"""
    now = now or datetime.now()
    when = label_time(text, now)
    if when is None:
        return text
    if re.fullmatch(CLOCK, text.strip(), re.I):
        return f"{text}（{NO_DAY}）" if when > now + timedelta(minutes=1) else text
    has_date = YMD.search(text) or MD.search(text)
    extra = ([] if has_date else [f"{when.month}月{when.day}日"]) + (
        [] if WEEK.search(text) else [f"星期{WEEKDAYS[when.weekday()]}"])
    return f"{text}（{' '.join(extra)}）" if extra else text


def dated_lines(lines: list[str], now: datetime | None = None) -> list[str]:
    """读到的一行行：时间标签写全日期；紧跟着又是一个标签的（中间只有撤回提示这类不算消息的）和最后剩下的标签去掉，
    不然它会被当成下一条的时间。"""
    return [dated(t, now) for i, t in enumerate(lines)
            if not (is_label(t) and (i + 1 == len(lines) or is_label(lines[i + 1])))]


DAY_AHEAD = {"今天": 0, "今晚": 0, "今早": 0, "明天": 1, "明早": 1, "明晚": 1, "大后天": 3, "后天": 2}
SAID_DAY = re.compile("|".join(DAY_AHEAD) + r"|(下周|下星期|这周|本周|周|星期)([一二三四五六日天])")
NOTES_MAX = 12  # 一次最多换算这么多句
QUOTE = 24      # 引原话时留几个字


def _meant(m: re.Match, said_on: datetime) -> datetime:
    """那天说的「明天」「周五」「下周三」是哪天。"""
    if m.group(0) in DAY_AHEAD:
        return said_on + timedelta(days=DAY_AHEAD[m.group(0)])
    want = WEEKDAYS.index(m.group(2)) if m.group(2) != "天" else 6
    monday = said_on - timedelta(days=said_on.weekday())
    if m.group(1).startswith("下"):
        return monday + timedelta(days=7 + want)
    day = monday + timedelta(days=want)
    return day if day.date() >= said_on.date() or m.group(1) in ("这周", "本周") else day + timedelta(days=7)


def day_notes(lines: list[str], now: datetime | None = None) -> str:
    """聊天（时间标签单独一行、旧的在上）里前几天的消息说到「明天」「周五」：按说话那天换算成几月几号，
    是今天、明天的写明，免得照着字面当成从现在算。没有是空。"""
    now = now or datetime.now()
    if sum(is_label(t) for t in lines) < 2 or label_order(lines, now) != 1:
        return ""
    today, said_on, out = _day(now, 0), None, []
    for line in lines:
        if (when := label_time(line, now)) is not None:
            said_on = _day(when, 0)
            continue
        if said_on is None or said_on >= today:
            continue
        for m in SAID_DAY.finditer(line):
            day = _meant(m, said_on)
            near = {0: "，就是今天", 1: "，就是明天"}.get((day - today).days, "，已经过了" if day < today else "")
            quote = re.sub(r"\s+", " ", line[max(0, m.start() - 4):m.start() + QUOTE])
            out.append(f"「{quote}」里的{m.group(0)} = {day.month}月{day.day}日 星期{WEEKDAYS[day.weekday()]}{near}")
    if not out:
        return ""
    return ("这些话是前几天说的，日子已经按说话那天换算好，回答照这个写几号：" + "；".join(dict.fromkeys(out[:NOTES_MAX])))


def cutoff_of(spec: str, now: datetime) -> datetime | None:
    """要从什么时候读起：「今天」「昨天」「3天」（今天和前两天）「一周」「本周」「12月1日」「2026-12-01」。认不出是 None。"""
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
        if m.group(2) == "小时":
            return now - timedelta(hours=n)
        return _day(now, n * {"天": 1, "周": 7, "个月": 30}[m.group(2)] - 1)  # 按日历天，今天算一天：「7天」是今天和前 6 天
    when = time_of(s, now)
    return when.replace(hour=0, minute=0, second=0, microsecond=0) if when is not None else None


RECENT = re.compile(r"(?:最近|近|过去)\s*((?:\d+|[一二两三四五六七八九十])\s*(?:天|周|个月))"
                    r"|((?:\d+|[一二两三四五六七八九十])\s*(?:天|周|个月))(?:以内|之内|内)")


def as_asked(spec: str, task: str, now: datetime | None = None) -> str:
    """用户说了「最近七天」：模型写成「7天前」「12月10日」会多算或少算一天，差不到一天半的就按用户的原话算，
    同一个问题每次都是同一段。"""
    now = now or datetime.now()
    said = RECENT.search(task)
    span = re.sub(r"\s", "", said.group(1) or said.group(2)) if said else ""
    mine, theirs = (cutoff_of(x, now) if x else None for x in (spec, span))
    near = mine is not None and theirs is not None and abs(mine - theirs) <= timedelta(days=1, hours=12)
    return span if near else spec


class OlderThan:
    """结尾标记：比 cutoff 早的那一条。和正则一样有 search（一段字里任一行比它早就算）和 pattern（说给模型听）。"""

    last = True  # 当开头用时（往上读聊天记录）：最后一条比它早的之后才是要的
    labels = False  # 这段内容的时间单独占一行（聊天）：只认时间标签，正文里说的日子不算

    def __init__(self, cutoff: datetime, spec: str, now: datetime) -> None:
        self.cutoff, self.now, self.pattern = cutoff, now, f"比「{spec}」早的"

    def search(self, text: str) -> bool:
        return any((t := time_of(ATTACHED.sub("", line), self.now)) is not None and t < self.cutoff
                   for line in text.splitlines() if not self.labels or _divides(line))


class NotBefore:
    """结尾标记：从 cutoff 那天起的第一个时间（往上读「昨天的」，读到「今天」为止）。只写钟点的标签是今天的。"""

    labels = False

    def __init__(self, cutoff: datetime, spec: str, now: datetime) -> None:
        self.cutoff, self.now, self.pattern = cutoff, now, f"从「{spec}」起的"

    def search(self, text: str) -> bool:
        for line in text.splitlines():
            label = _divides(line)
            if self.labels and not label:
                continue
            when = time_of(ATTACHED.sub("", line), self.now) or (_day(self.now, 0) if label else None)
            if when is not None and when >= self.cutoff:
                return True
        return False


def _day_spec(spec: str, now: datetime) -> datetime | None:
    """写的是日子才算（「昨天」「3天」「12月1日」）；一句话里提到日子的是内容，不是日子。"""
    if not spec.strip() or (time_of(spec, now) is not None and not is_label(spec.replace("以来", ""))):
        return None
    return cutoff_of(spec, now)


def day_range(start: str, end: str, now: datetime | None = None) -> tuple:
    """「从哪天起、到哪天为止（不含）」的两头标记：(比 start 早的, 从 end 起的)。写的不是日子的那头是 None。"""
    now = now or datetime.now()
    a, b = _day_spec(start, now), _day_spec(end, now)
    if a is not None and b is not None and b <= a:  # 「从昨天到昨天」：就是那一天
        b = a + timedelta(days=1)
    return (OlderThan(a, start.strip(), now) if a is not None else None,
            NotBefore(b, end.strip(), now) if b is not None else None)


class AnyOf:
    """几个结尾标记任一个出现就算（「读到张三，或者到了昨天」）。"""

    def __init__(self, *marks) -> None:
        self.marks = [m for m in marks if m is not None]
        self.last = any(getattr(m, "last", False) for m in self.marks)
        self.pattern = "、或".join(said(m) for m in self.marks)

    @property
    def labels(self) -> bool:
        return any(getattr(m, "labels", False) for m in self.marks)

    @labels.setter
    def labels(self, on: bool) -> None:
        for m in self.marks:
            if hasattr(m, "labels"):
                m.labels = on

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
