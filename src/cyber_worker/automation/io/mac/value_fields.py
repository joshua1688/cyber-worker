"""网页上不是直接打字的输入控件：日期 / 时间框（AXDateTimeArea）、滑块（AXSlider）。

列给模型时和输入框一个样，写明要什么格式；打字时由程序设好：日期里的年月日时分各是一格，
和滑块一样一格一格加减到要的数（键盘填法跟系统的地区格式走，有的先日后月，加减不受影响）。设完读回来核对。
"""
from __future__ import annotations

import re
import time

from cyber_worker.automation.io.mac import ax

ROLES = frozenset({"AXDateTimeArea", "AXSlider"})
PARTS = {"year": "年", "month": "月", "day": "日", "hour": "时", "minutes": "分", "minute": "分",
         "seconds": "秒", "second": "秒",
         # 格子的名字跟着那个程序的语言走
         "年": "年", "月": "月", "日": "日", "天": "日", "小时": "时", "时": "时", "分钟": "分",
         "分": "分", "秒": "秒", "秒钟": "秒"}
DATE = re.compile(r"(?P<年>\d{4})\s*[-/.年]\s*(?P<月>\d{1,2})\s*[-/.月]\s*(?P<日>\d{1,2})")
PACKED = re.compile(r"(?<!\d)(?P<年>(?:19|20)\d\d)(?P<月>\d\d)(?P<日>\d\d)(?!\d)")
CLOCK = re.compile(r"(?P<时>\d{1,2})\s*[:：点]\s*(?P<分>\d{1,2})")
STEPS_MAX = 250   # 一格最多加减这么多下（出生年份从今年往回数）
STEP_WAIT = 0.4   # 按一下最多等这么久看它变没变


def cells(area) -> dict[str, object]:
    """日期框里的每一格：年 / 月 / 日 / 时 / 分 → 控件。"""
    found = ax.walk(area, lambda e: ax.attr(e, "AXRole") == "AXIncrementor")
    named = ((PARTS.get(str(ax.attr(e, "AXTitle") or ax.attr(e, "AXDescription") or "").strip().casefold()), e) for e in found)
    return {name: e for name, e in named if name}


def _number(element) -> int:
    value = ax.attr(element, "AXValue")
    return round(value) if isinstance(value, int | float) else 0


def wanted(text: str, names) -> dict[str, int] | None:
    """写的字 → 每一格该是多少；缺了格子要的、日子不存在的是 None。"""
    day = DATE.search(text) or PACKED.search(text)
    clock = CLOCK.search(text[day.end():] if day else text)
    got = {k: int(v) for m in (day, clock) if m for k, v in m.groupdict().items()}
    if "秒" in names:
        got.setdefault("秒", 0)
    if not set(names) <= set(got) or not (1 <= got.get("月", 1) <= 12 and 1 <= got.get("日", 1) <= 31
                                          and got.get("时", 0) < 24 and got.get("分", 0) < 60):
        return None
    return {n: got[n] for n in names}


def reading(element, role: str) -> str:
    """现在填的是什么，写成和要求的格式一样；空的是空字。"""
    if role == "AXSlider":
        value = ax.attr(element, "AXValue")
        return f"{value:g}" if isinstance(value, int | float) else ""
    now = {name: _number(e) for name, e in cells(element).items()}
    if not any(now.values()):
        return ""
    day = f"{now['年']:04d}-{now['月']:02d}-{now['日']:02d}" if {"年", "月", "日"} <= now.keys() else ""
    clock = f"{now['时']:02d}:{now['分']:02d}" if {"时", "分"} <= now.keys() else ""
    return " ".join(x for x in (day, clock) if x)


def format_note(element, role: str) -> str:
    """要写成什么样。"""
    if role == "AXSlider":
        low, high = ax.attr(element, "AXMinValue"), ax.attr(element, "AXMaxValue")
        ends = isinstance(low, int | float) and isinstance(high, int | float) and abs(high) < 1e9
        return f"滑块，写 {low:g} 到 {high:g} 的数" if ends else "滑块，写数"
    names = cells(element)
    if not names:
        return "日期 / 时间，点开它在日历上选"
    shape = " ".join(x for x in ("2027-01-05" if "年" in names else "", "09:30" if "时" in names else "") if x)
    return f"{'日期' if '年' in names else '时间'}，写成 {shape}"


def fill(element, role: str, text: str) -> str | None:
    """设成 text。成了是 None，没成返回现在的内容。"""
    if role == "AXSlider":
        m = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
        if m is None:
            return reading(element, role)
        return None if _step_to(element, float(m[0])) else reading(element, role)
    parts = cells(element)
    want_parts = wanted(text, tuple(parts))
    if not want_parts:  # 写得不全，或者一格都认不出：不能当成设好了
        return reading(element, role) or "空的"
    for name in sorted(parts, key=lambda n: "年月日时分秒".index(n)):  # 先年月再日：2 月没有 30 号
        if not _step_to(parts[name], want_parts[name]):
            return reading(element, role) or "空的"
    return None


def _step_to(cell, want: float) -> bool:
    now, last = ax.attr(cell, "AXValue"), None
    for _ in range(STEPS_MAX):
        if now == want:
            return True
        up = not isinstance(now, int | float) or now < want
        if last is not None and up != last:  # 一格跨过去了：停不到正好这个数
            return False
        last = up if now else None  # 空的日期（0）加一下会跳到今年，不算跨过去
        if ax.AX.AXUIElementPerformAction(cell, "AXIncrement" if up else "AXDecrement") != 0:
            return False
        end, before = time.monotonic() + STEP_WAIT, now
        while (now := ax.attr(cell, "AXValue")) == before:
            if time.monotonic() > end:
                return False
            time.sleep(0.005)
    return False
