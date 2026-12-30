"""一份安排前后对不对得上（internal consistency）。

- daily_mismatch：开头说「每天动 30–40 分钟」，后面有几天只排了 15 分钟。
- near_duplicates：说好不重样的几套搭配里，有一套只是另一套多加一件。
"""
from __future__ import annotations

import re

_UNIT = r"(分钟|小时|步|杯)"
_AMOUNT = rf"(\d+(?:\.\d+)?)\s*(?:(?:[-–—~～]|到|至)\s*(\d+(?:\.\d+)?)\s*)?{_UNIT}"
_DAILY = re.compile(rf"(?:每天|每日|天天)[^。！？；;\n\d]{{0,12}}{_AMOUNT}")
_DAY = re.compile(r"^[\s#*【|\-•]*(?:(?:周|星期)[一二三四五六日天]|第\s*(?:\d+|[一二三四五六七八九十])\s*天|Day\s*\d+)", re.I)
_REST = re.compile(r"休息|放松日|不练|不动")


def _days(answer: str) -> list[tuple[str, str]]:
    """一天一段：[(这天的叫法, 这天写的全部内容)]。空一行又不是下一天的，算这份安排写完了。"""
    out: list[tuple[str, str]] = []
    gap = False
    for line in answer.split("\n"):
        if m := _DAY.match(line):
            out.append((m[0].strip(" #*【|-•"), line))
        elif out and line.strip() and not (gap and _DAILY.search(line)):
            out[-1] = (out[-1][0], out[-1][1] + "\n" + line)
        gap = not line.strip()
    return out


def daily_mismatch(answer: str) -> str:
    """总说的「每天多少」和一天天排的对不上：说清哪几天、差在哪，没有是空的。写明休息的那天不算。"""
    days = _days(answer)
    if len(days) < 3:
        return ""
    head = answer[:answer.find(days[0][1].split("\n")[0])]
    for m in _DAILY.finditer(head):
        low, unit = float(m[1]), m[3]
        wrong = []
        for name, body in days:
            found = [(float(x[1]), float(x[2] or x[1])) for x in re.finditer(_AMOUNT, body) if x[3] == unit]
            if found and not _REST.search(body) and sum(b for _a, b in found) < low:  # 一天里几样加起来还不够
                wrong.append(name)
        if wrong:
            return (f"前面说{m[0]}，{'、'.join(wrong[:7])}排的却不到这么多：两边改成一致，"
                    "要么把那几天加够，要么前面照实写")
    return ""


_COMBO = re.compile(r"^\s*(?:\d+[.、)）]|[-•]|(?:周|星期)[一二三四五六日天]|第.{1,3}[天套])[\s：:]*(.+[+＋].+)$", re.M)
_DISTINCT = re.compile(r"不重样|不重复|不一样|各不相同")


def near_duplicates(text: str, answer: str) -> str:
    """用户要几样不重样的搭配（一行一套，用 + 连着）：有两套一模一样，或者只差多加一件。说清是哪两套，没有是空的。"""
    if not _DISTINCT.search(text):
        return ""
    rows = [frozenset(re.sub(r"[（(].*?[）)]|[\s*]", "", x) for x in re.split(r"[+＋]", m[1])) for m in _COMBO.finditer(answer)]
    for j, later in enumerate(rows):
        for i, first in enumerate(rows[:j]):
            if len(first) > 1 and (first <= later or later <= first) and len(first ^ later) <= 1:
                extra = "、".join(first ^ later)
                return (f"第 {j + 1} 套和第 {i + 1} 套" + (f"只差一件{extra}" if extra else "一样")
                        + "，不算不重样：换掉其中一套的主要几件，拿他有的东西重新配")
    return ""
