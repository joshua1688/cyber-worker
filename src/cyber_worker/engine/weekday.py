"""回答里「几月几号（星期几）」对着日历核对：星期由程序算，模型常推错，也会照抄以前写错的。"""

from __future__ import annotations

import re
from datetime import date

DAYS = "一二三四五六日"
PAIR = re.compile(r"(?:(?P<y>\d{4})\s*[年/.-]\s*)?(?<!\d)(?P<m>\d{1,2})\s*[月/-]\s*(?P<d>\d{1,2})\s*[日号]?\s*[（(，,\s]?\s*"
                  r"(?:周|星期)(?P<w>[一二三四五六日天])")

DAY_FIRST = re.compile(r"(?:周|星期)(?P<w>[一二三四五六日天])\s*[（(]\s*(?:(?P<y>\d{4})\s*[年/.-]\s*)?(?P<m>\d{1,2})\s*[月/-]\s*"
                       r"(?P<d>\d{1,2})\s*[日号]?\s*[）)]")

_YEAR = re.compile(r"(?<!\d)(20\d{2})\s*年")
_FULL = re.compile(r"(?<!\d)(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")


def _written(text: str) -> set[tuple[int, int, str]]:
    """里面写着的（月, 日, 星期几）：不管空格、括号怎么写。"""
    return {(int(m["m"]), int(m["d"]), m["w"].replace("天", "日")) for p in (PAIR, DAY_FIRST) for m in p.finditer(text)}


def _as_written(m: re.Match, there: set[tuple[int, int, str]]) -> bool:
    return (int(m["m"]), int(m["d"]), m["w"].replace("天", "日")) in there


def right_day(m: re.Match, today: date, year: int | None = None) -> str:
    """这一处该是星期几；没有这一天（2月30日、版本号）是空的。没写年份的按 year（前面说过在讲哪年），
    都没有按离今天最近的那个算。"""
    days = []
    for y in [int(m["y"])] if m["y"] else [year] if year else [today.year - 1, today.year, today.year + 1]:
        try:
            days.append(date(y, int(m["m"]), int(m["d"])))
        except ValueError:
            continue
    return DAYS[min(days, key=lambda x: abs((x - today).days)).weekday()] if days else ""


def _year_of(m: re.Match, answer: str, today: date, voted: int | None) -> int | None:
    """这一处没写年份的日期讲的是哪年：小标题写着的；多数星期对得上的；前文只提过的那一年。"""
    before = answer[:m.start()]
    if (year := _year_told(before, today, heads_only=True)) or (year := voted):
        return year
    if right_day(m, today) == m["w"].replace("天", "日"):  # 离今天最近的那天就是这个星期：前文的年份说的是别的事
        return None
    year = _year_told(before, today)
    full = [f for f in _FULL.finditer(before) if int(f[1]) == year]
    if year is None or len(full) < len([y for y in _YEAR.findall(before) if int(y) == year]):
        return year
    try:  # 年份只出现在「2026年11月5日发的」里：跟在后面的 1 月是第二年的，取离它最近的
        said = date(year, int(full[-1][2]), int(full[-1][3]))
        return min((year - 1, year, year + 1), key=lambda y: abs((date(y, int(m["m"]), min(28, int(m["d"]))) - said).days))
    except ValueError:
        return year


def _year_told(before: str, today: date, heads_only: bool = False) -> int | None:
    """只认去年到明年的。前面最近一个小标题里写的是哪年；小标题没写年份、或没有小标题，看前文是不是只提过一个年份。"""
    def near(text: str) -> list[int]:
        return [y for x in _YEAR.findall(text) if abs((y := int(x)) - today.year) <= 1]

    heads = [ln for ln in before.splitlines() if ln.lstrip().startswith(("#", "**"))]
    for ln in reversed(heads):
        if got := near(ln):
            return got[-1]
    if heads_only:
        return None
    years = set(near(before))
    return years.pop() if len(years) == 1 else None


def _year_voted(answer: str, today: date) -> int | None:
    """没写年份的日期里，多数的星期和哪一年的日历对得上，讲的就是那一年；不到三处、不过半的不算。"""
    pairs = [m for m in PAIR.finditer(answer) if not m["y"]]
    fits = {y: sum(right_day(m, today, y) == m["w"].replace("天", "日") for m in pairs)
            for y in (today.year - 1, today.year, today.year + 1)}
    best = max(fits, key=lambda y: fits[y])
    return best if fits[best] >= 3 and fits[best] * 2 > len(pairs) else None


def wrong_days(answer: str, material: str = "", today: date | None = None) -> list[str]:
    """写错的星期：「2月1日（周日）其实是星期一」。改字只能改对写法，照错的星期排出来的日子要重新排。"""
    right = put_weekdays_right(answer, material, today)
    pairs = zip(PAIR.finditer(answer), PAIR.finditer(right), strict=False)
    return [_told(a, b["w"], today or date.today()) for a, b in pairs if a[0] != b[0]] + wrong_dates(answer, material, today)


def _told(m: re.Match, right: str, today: date) -> str:
    """写了年份、星期是另一年的：多半是年份写错了，说出哪一年才对得上。"""
    plain = PAIR.search(f"{m['m']}月{m['d']}日周{m['w']}") if m["y"] else None
    for y in (today.year, today.year + 1, today.year - 1):
        if plain is not None and right_day(plain, today, y) == m["w"].replace("天", "日"):
            return f"「{m[0]}」对不上：{m['y']} 年这天是星期{right}，{y} 年这天才是周{m['w']}"
    return f"「{m[0]}」其实是星期{right}"


def wrong_dates(answer: str, material: str = "", today: date | None = None) -> list[str]:
    """「下周三（1月7日）」：先说星期、括号里是日子的，日子算错了。改哪个得看前后文，程序只指出来。"""
    now = today or date.today()
    voted = _year_voted(answer, now)
    there = _written(material)
    out = []
    for m in DAY_FIRST.finditer(answer):
        right = right_day(m, now, _year_of(m, answer, now, voted))
        if right and right != m["w"].replace("天", "日") and not _as_written(m, there):
            out.append(f"「{m[0]}」对不上：这天是星期{right}")
    return out


def put_weekdays_right(answer: str, material: str = "", today: date | None = None) -> str:
    """星期写错的换成对的。material：这次读到的内容，那里就这么写的（可能是别的年份）不动。"""
    now = today or date.today()

    voted = _year_voted(answer, now)
    there = _written(material)

    def fix(m: re.Match) -> str:
        right = right_day(m, now, _year_of(m, answer, now, voted))
        if not right or right == m["w"].replace("天", "日") or _as_written(m, there):
            return m[0]
        return m[0][:-1] + right

    return PAIR.sub(fix, answer)


def _away(m: re.Match, year: int, today: date) -> int:
    """这个月日放在这一年，离今天几天；没有这一天的排最后。"""
    try:
        return abs((date(year, int(m["m"]), int(m["d"])) - today).days)
    except ValueError:
        return 9999


def add_mismatch_note(answer: str, own: str, today: date | None = None) -> str:
    """用户的话、他自己的文件里日子和星期就对不上，回答照抄了：不替他改（错的可能是日子），末尾说清楚哪里对不上。"""
    now = today or date.today()
    years = {int(y) for y in _YEAR.findall(own)}
    if years and now.year not in years and now.year + 1 not in years:  # 往年的文件：那年是对的
        return answer
    there, told = _written(own), []
    for m in [*PAIR.finditer(answer), *DAY_FIRST.finditer(answer)]:
        year = int(m["y"]) if m["y"] else min((now.year, now.year + 1, now.year - 1), key=lambda y: _away(m, y, now))
        right = right_day(m, now, year)
        if right and right != m["w"].replace("天", "日") and _as_written(m, there):
            told.append(f"{year} 年 {int(m['m'])} 月 {int(m['d'])} 日是周{right}，原来写的是周{m['w']}")
    told = [x for x in dict.fromkeys(told) if x.split("，")[0] not in answer]
    return f"{answer.rstrip()}\n\n{'；'.join(told[:2])}：看看是日子写错了还是星期写错了。" if told else answer
