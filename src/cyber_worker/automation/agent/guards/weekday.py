"""回答里「几月几号（星期几）」对着日历核对：星期由程序算，模型常推错，也会照抄以前写错的。"""

from __future__ import annotations

import re
from datetime import date

DAYS = "一二三四五六日"
PAIR = re.compile(r"(?:(?P<y>\d{4})\s*[年/.-]\s*)?(?<!\d)(?P<m>\d{1,2})\s*[月/-]\s*(?P<d>\d{1,2})\s*日?\s*[（(，,\s]?\s*"
                  r"(?:周|星期)(?P<w>[一二三四五六日天])")


_YEAR = re.compile(r"(?<!\d)(20\d{2})\s*年")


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


def _year_told(before: str, today: date) -> int | None:
    """只认去年到明年的。前面最近一个小标题里写的是哪年；小标题没写年份、或没有小标题，看前文是不是只提过一个年份。"""
    def near(text: str) -> list[int]:
        return [y for x in _YEAR.findall(text) if abs((y := int(x)) - today.year) <= 1]

    heads = [ln for ln in before.splitlines() if ln.lstrip().startswith(("#", "**"))]
    for ln in reversed(heads):
        if got := near(ln):
            return got[-1]
    years = set(near(before))
    return years.pop() if len(years) == 1 else None


def _year_voted(answer: str, today: date) -> int | None:
    """没写年份的日期里，多数的星期和哪一年的日历对得上，讲的就是那一年；不到三处、不过半的不算。"""
    pairs = [m for m in PAIR.finditer(answer) if not m["y"]]
    fits = {y: sum(right_day(m, today, y) == m["w"].replace("天", "日") for m in pairs)
            for y in (today.year - 1, today.year, today.year + 1)}
    best = max(fits, key=lambda y: fits[y])
    return best if fits[best] >= 3 and fits[best] * 2 > len(pairs) else None


def put_weekdays_right(answer: str, material: str = "", today: date | None = None) -> str:
    """星期写错的换成对的。material：这次读到的内容，那里就这么写的（可能是别的年份）不动。"""
    now = today or date.today()

    voted = _year_voted(answer, now)

    def fix(m: re.Match) -> str:
        right = right_day(m, now, _year_told(answer[:m.start()], now) or voted)
        if not right or right == m["w"].replace("天", "日") or m[0] in material:
            return m[0]
        return m[0][:-1] + right

    return PAIR.sub(fix, answer)
