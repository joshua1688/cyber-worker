"""算式里的日期（date arithmetic）：日期加减天数、月数，两个日期相差几天。结果由程序算，不让模型心算。"""
from __future__ import annotations

import ast
import calendar
import datetime as dt
import re

DAYS = "一二三四五六日"
_DATE = re.compile(r"(?<![\d.])(\d{4})\s*(?:-|/|\.|年)\s*(\d{1,2})\s*(?:-|/|\.|月)\s*(\d{1,2})(?![\d.])\s*[日号]?")
_STRICT = re.compile(r"\d{4}-\d{2}-\d{2}|\d{4}\s*年")  # 「2026/12/1」也可能是连着除，光有它不当日期
_SPAN = re.compile(r"(?<![\d.])(\d+)\s*(个月|年|周|天)")
_MONTHS = {"个月": 1, "年": 12}


def _span(m: re.Match) -> str:
    n = int(m[1])
    return repr(f"{n * _MONTHS[m[2]]}m") if m[2] in _MONTHS else str(n * 7 if m[2] == "周" else n)


def literals(expr: str, today: dt.date | None = None) -> str:
    """把式子里的日期、「今天」、「3个月」换成算得了的写法；没有日期的原样还回去。"""
    if "今天" not in expr and not _STRICT.search(expr):
        return expr
    out = _DATE.sub(lambda m: repr(dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()), expr)
    out = out.replace("今天", repr((today or dt.date.today()).isoformat()))
    return _SPAN.sub(_span, out)


def _shifted(day: dt.date, months: int) -> dt.date:
    """往后几个月的同一天；那个月没有这一天的算月底。"""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return dt.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def value(text: str) -> dt.date | str:
    return text if text.endswith("m") else dt.date.fromisoformat(text)


def combine(op: ast.operator, a, b):
    """一边是日期的加减。"""
    if isinstance(op, ast.Sub) and isinstance(a, dt.date) and isinstance(b, dt.date):
        return (a - b).days
    if isinstance(op, ast.Add) and isinstance(b, dt.date):
        a, b = b, a
    if isinstance(op, (ast.Add, ast.Sub)) and isinstance(a, dt.date) and not isinstance(b, dt.date):
        sign = 1 if isinstance(op, ast.Add) else -1
        if isinstance(b, str):
            return _shifted(a, sign * int(b[:-1]))
        if float(b).is_integer():
            return a + dt.timedelta(sign * int(b))
    raise ValueError("日期只能加减整天数、几个月，或者两个日期相减")


_MONTH_DAY = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])\s*(?:月|[-/.])\s*(3[01]|[12]\d|0?[1-9])(?!\d)")


def unseen(exprs: list[str], seen: str, today: dt.date | None = None) -> list[str]:
    """算式里写的日子，用户的话和读到的内容里都没有：多半是心算出来的。"""
    known = {(int(m[1]), int(m[2])) for m in _MONTH_DAY.finditer(seen)}
    known |= {(int(m[2]), int(m[3])) for m in _DATE.finditer(seen)}
    now = today or dt.date.today()
    out = []
    for expr in exprs:
        if not _STRICT.search(expr):
            continue
        for m in _DATE.finditer(expr):
            day = (int(m[2]), int(m[3]))
            if day not in known and day != (now.month, now.day) and day != (1, 1) and day != (12, 31):
                out.append(m[0].strip())
    return list(dict.fromkeys(out))


def described(got: str, today: dt.date | None = None) -> str:
    """算出来是日期的，写上周几、离今天几天；别的原样。"""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", got):
        return got
    day = dt.date.fromisoformat(got)
    left = (day - (today or dt.date.today())).days
    near = "就是今天" if not left else f"还有 {left} 天" if left > 0 else f"过了 {-left} 天"
    return f"{got}（周{DAYS[day.weekday()]}，{near}）"
