"""按钟点读一段（「12:00 到 18:00」的车次、排片、日程）：每一条都写着钟点、整列按时间从早到晚排的内容。

只看画面上写的钟点和它们怎么变，不认是哪个程序。一条里常有两个钟点（开始和结束），整屏都过了才算读完这一段；
钟点没有越往下越晚的（按价格排的），不提前停。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from itertools import pairwise
from statistics import median

CLOCK = re.compile(r"(?<![\d:：.])([01]?\d|2[0-3])[:：]([0-5]\d)(?![\d:：])")
SPOKEN = re.compile(r"(?<!\d)(?:[01]?\d|2[0-3])\s*[点时](?:[0-5]?\d\s*分|整)")  # 控件报出来的写法：「17点59分」「18点整」
SPEC = re.compile(r"(凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*(\d{1,2})(?:[:：]([0-5]\d)|\s*[点时](半)?)")
LATE = ("下午", "傍晚", "晚上")
DAY = 24 * 60
PAST_MIN = 4  # 连着这么多个钟点都过了结尾才算过了：相邻两条的先后常有小颠倒
BEFORE_MIN = 2  # 画面上至少这么多个比开头早的才算没翻过头：状态栏自己就有一个钟点
LISTED_MIN = 6  # 一屏上至少这么多个钟点才算一长列带钟点的：聊天一屏只有两三个
ORDER_MIN = 3  # 至少这么多个钟点才看得出先后
SWAPPED = 60  # 相邻两条早晚差在这么多分钟以内的颠倒，还算按时间排的
GAP = 240  # 相邻两条隔了这么多分钟以上：多半是按别的排、碰巧一个比一个晚；真这么稀的列表也用不着跳
_SPOKEN_FIRST = re.compile(r"(?<!\d)([01]?\d|2[0-3])\s*[点时](?:([0-5]?\d)\s*分|整)")
SEEK_HINT = "（这一列写着钟点：要找某一段时间的，用 read_all 把 from / to 写成钟点，程序直接跳过去读，不要一屏屏划）"
RISING = 0.7  # 一屏屏往下，钟点变晚的占这么多才算按时间排的


def minutes_of(spec: str) -> int | None:
    """「12:00」「下午2点」「14点半」→ 一天里的第几分钟。写的不只是钟点就是 None。"""
    m = SPEC.fullmatch(spec.strip())
    if m is None or int(m.group(2)) > 24:
        return None
    hour = int(m.group(2))
    if m.group(1) in LATE and hour < 12:
        hour += 12
    return hour * 60 + (int(m.group(3)) if m.group(3) else 30 if m.group(4) else 0)


def clocks(text: str) -> list[int]:
    """一行里后一个钟点小很多的（23:10 开、01:05 到）是第二天的：接着往上加，不当成一大早。"""
    out: list[int] = []
    for line in text.splitlines():
        last = 0
        for h, m in CLOCK.findall(line):
            at = int(h) * 60 + int(m)
            last = at + DAY if last - at > DAY // 2 else at
            out.append(last)
    return out


def said_clock(at: int) -> str:
    return f"{at // 60 % 24:02d}:{at % 60:02d}"


def many_clocks(texts: Iterable[str]) -> bool:
    """画面上是不是一长列带钟点的，不管怎么排。"""
    return sum(len(clocks(t)) + len(SPOKEN.findall(t)) for t in texts) >= LISTED_MIN


def jumbled(texts: Iterable[str]) -> bool:
    """一长列带钟点、但不是从早到晚的：按用时、价格排的。"""
    texts = list(texts)
    return many_clocks(texts) and not in_order(texts)


def by_clock(texts: Iterable[str]) -> bool:
    """画面上是不是一长列带钟点、从早排到晚的（车次、排片、日程）。按用时、价格排的不算。"""
    texts = list(texts)
    return many_clocks(texts) and in_order(texts)


def in_order(texts: Iterable[str]) -> bool:
    """各条打头的钟点是不是从早到晚。相邻几条的小颠倒不算乱；开始、结束各占一格的，两列分开看。"""
    texts = list(texts)
    starts = [got[0] for t in texts if (got := clocks(t))]  # 一个钟点都没有、只有一两个：看不出乱，算是
    if len(starts) < ORDER_MIN:  # 钟点只写在念出来的那句里（「13点5分从…出发」）
        starts = [int(m[1]) * 60 + int(m[2] or 0) for t in texts if (m := _SPOKEN_FIRST.search(t))]
    ways = [(starts,)] + ([(starts[::2], starts[1::2])] if len(starts) > ORDER_MIN else [])  # 太少的分开了看不出乱
    return any(all(-SWAPPED <= b - a <= GAP for column in way for a, b in pairwise(column)) for way in ways)


class ClockSpan:
    """要读的那一段，和一路读过来看到的钟点。start、end 是一天里的第几分钟，没写的那头是 None。"""

    def __init__(self, start: int | None, end: int | None) -> None:
        self.start, self.end = start, end
        self.lows: list[int] = []  # 每一屏新内容里最早的钟点
        self._past = 0  # 连着多少个钟点都过了结尾
        self._mixed = False  # 见过一屏钟点是乱的：不是按时间排的，后面还可能有要的那几条

    @classmethod
    def of(cls, start: str, end: str) -> ClockSpan | None:
        """两头写的都是钟点（或只写了一头）才算；一头是钟点、一头是别的，照原来的标记读。"""
        got = [minutes_of(x) if x.strip() else None for x in (start, end)]
        if all(x is None for x in got) or any(x.strip() and g is None for x, g in zip((start, end), got, strict=True)):
            return None
        return cls(got[0], got[1]) if got[0] is None or got[1] is None or got[0] < got[1] else None

    @property
    def pattern(self) -> str:
        a, b = (said_clock(x) if x is not None else "" for x in (self.start, self.end))
        return f"{a}–{b}" if a and b else f"{a} 以后" if a else f"{b} 以前"

    def rising(self) -> bool:
        steps = [b - a for a, b in pairwise(self.lows) if a != b]
        return bool(steps) and sum(s > 0 for s in steps) >= RISING * len(steps)

    def passed(self, text: str) -> bool:
        """又读到这些新内容：已经整个过了结尾没有。"""
        got = clocks(text)
        if not got:
            return False
        self.lows.append(min(got))
        self._mixed = self._mixed or not in_order(text.splitlines())
        if self.end is None:
            return False
        self._past = self._past + len(got) if min(got) >= self.end else 0
        return self._past >= PAST_MIN and self.rising() and not self._mixed

    def early(self, text: str) -> bool:
        """这一屏还在开头前面：过半的钟点都比开头早，可以往下跳。"""
        got = clocks(text)
        return self.start is not None and len(got) >= BEFORE_MIN and sum(t < self.start for t in got) * 2 > len(got)

    def beyond(self, text: str) -> bool:
        """这一屏已经在开头后面了：再往上翻才看得到开头。"""
        got = clocks(text)
        return self.start is not None and len(got) >= BEFORE_MIN and sum(t < self.start for t in got) < BEFORE_MIN

    @staticmethod
    def middle(text: str) -> float | None:
        """这一屏大约到几点了：每行只看第一个钟点（几点开），几点到的有早有晚，会把快慢看反。"""
        got = [c[0] for line in text.splitlines() if (c := clocks(line))]
        return median(got) if got else None
