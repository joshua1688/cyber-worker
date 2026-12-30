"""滚轮选择器（选时间、日期、城市）：看着读数一段段拨，直到中间那一行就是要的值。

不管平台：read() 给出这一列现在看得到的字（从上到下），drag(points) 让手指竖着拖这么多（正数往下）。
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise

from cyber_worker.automation.locator.text import normalize

ROUNDS = 25          # 最多拨这么多下
SETTLE_TRIES, SETTLE_GAP = 12, 0.12
START_SHARE = 0.8    # 起手最多离中线半个滚轮的这么多
STUCK = 2            # 连着这么多下没动：这个方向到头了
NUMBER = re.compile(r"\d+")


@dataclass(frozen=True)
class Row:
    text: str
    y: float


class PickerError(RuntimeError):
    pass


def _number(text: str) -> int | None:
    found = NUMBER.findall(text)
    return int(found[0]) if len(found) == 1 else None


def same(a: str, b: str) -> bool:
    """「07」「7」「7时」是同一个值；带了不同单位的不是。"""
    a, b = normalize(a), normalize(b)
    if a == b:
        return True
    x, y = _number(a), _number(b)
    if x is None or x != y:
        return False
    unit_a, unit_b = NUMBER.sub("", a), NUMBER.sub("", b)
    return not unit_a or not unit_b or unit_a == unit_b


def stroke(points: float, middle: float, half: float) -> tuple[float, float]:
    """拖 points 这么远，手指从哪到哪（y）。起手一定落在滚轮里（中线上下 half 以内），不然滚的是外面的页面；走出去没关系。"""
    back = min(abs(points) / 2, half * START_SHARE)
    start = middle - (back if points > 0 else -back)
    return start, start + points


def _settled(read: Callable[[], list[Row]], sleep: Callable[[float], None]) -> list[Row]:
    """等滚轮停稳：连着两次读到的一样。"""
    rows = read()
    for _ in range(SETTLE_TRIES):
        sleep(SETTLE_GAP)
        again = read()
        if again and again == rows:
            return again
        rows = again
    return rows


def _row_height(rows: list[Row], default: float) -> float:
    gaps = sorted(b.y - a.y for a, b in pairwise(rows) if b.y - a.y > 1)
    return gaps[len(gaps) // 2] if gaps else default


def turn_to(value: str, read: Callable[[], list[Row]], drag: Callable[[float], None], middle: float, reach: float,
            default_row: float, sleep: Callable[[float], None] = time.sleep) -> str:
    """拨到 value，返回中间那一行最后的字。middle：选中那一行的 y；reach：一下最多拖多远。"""
    goal = _number(normalize(value))
    way, stuck, turned = 1, 0, False  # way 1 = 往后面的值走（手指往上）
    rows = _settled(read, sleep)
    for _ in range(ROUNDS):
        if not rows:
            raise PickerError("这里读不到滚轮上的字")
        now = min(rows, key=lambda r: abs(r.y - middle))
        if same(now.text, value):
            return now.text
        height = _row_height(rows, default_row)
        seen = next((r for r in rows if same(r.text, value)), None)
        here = _number(normalize(now.text))
        if seen is not None:
            move = middle - seen.y
        elif goal is not None and here is not None and not turned:
            after = [_number(normalize(r.text)) for r in rows if r.y > now.y]
            below = next((n for n in after if n is not None and n != here), None)
            step = below - here if below is not None and abs(below - here) <= 60 else 1
            if abs(step) > 30:  # 下一行绕回开头（59 → 00）：看不出一格差多少
                step = 1
            away = (goal - here) / step
            way = 1 if away > 0 else -1
            move = -way * min(reach, max(1.0, abs(away)) * height)
        else:
            move = -way * reach
        drag(max(-reach, min(reach, move)))
        before, rows = rows, _settled(read, sleep)
        if [r.text for r in rows] != [r.text for r in before]:
            stuck = 0
            continue
        stuck += 1
        if stuck >= STUCK:
            if turned:
                break
            way, turned, stuck = -way, True, 0
    now_text = min(rows, key=lambda r: abs(r.y - middle)).text if rows else ""
    raise PickerError(f"没拨到「{value}」，现在停在「{now_text}」：这个滚轮上可能没有这个值，或者写法不一样")
