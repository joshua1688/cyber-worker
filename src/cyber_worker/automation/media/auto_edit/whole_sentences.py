"""剪下一段时把两头挪到整句话的边上：给的只是大概的时间，照着切常切在半句话中间。"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from . import condense

AROUND = 35.0  # 每一头听前后多少秒（比最长的一句长，才看得到这句的头尾）
NEAR = 1.0     # 只多出 / 少了这么一点：不为它多带一整句，挪到近的那边
INSIDE = 0.15  # 离句子边上这么近就是没切着话
BREATH = 0.15  # 句子前后留的一口气

# 列举：「第二，…」「其次…」是后面几条，「第一」「首先」是头一条；「第二天」「第二次」这种不是列举
_LATER = re.compile(r"(?:第[二三四五六七八九十2-9]+(?:[，、,：:]|[点条个](?!人)|是|就是)|其次|再次|再者)")
_FIRST = re.compile(r"(?:第[一1](?:[，、,：:]|[点条个](?!人)|是|就是)|首先|其一)")
# 引出列举的那句：「有三个核心问题」
_INTRO = re.compile(r"[两二三四五六七八九十几2-9]大?(?:[个点条种件步]|方面|原因|问题|理由|风险)")

# 成对的关联词：说了前半句，后半句才是要说的
_PAIRS = tuple((re.compile(a), re.compile(b)) for a, b in (
    (r"非但|不但|不仅|不光|不只是", r"而且|反而|反倒|还|也|更"), (r"虽然|尽管", r"但|可是|不过|却|还是"),
    (r"如果|要是|只要|一旦|假如", r"就|那|会|才"), (r"不是", r"而是|就是|是"), (r"因为|由于", r"所以|就|才|于是")))

Listen = Callable[[float, float], list[dict]]  # (开始, 结束) 秒 → 这一截里的一句句话 {start, end, text}，时间按整个视频算


def _cut_sentence(t: float, listen: Listen) -> dict | None:
    """这一刻切在哪句话中间；没切着话是 None。"""
    units = condense.units(listen(max(0.0, t - AROUND), t + AROUND))
    return next((u for u in units if u["start"] + INSIDE < t < u["end"] - INSIDE), None)


Span = tuple[float, float]
SHORTEST = 1.0  # 错开以后剩不到这么多秒就不要了


def apart(spans: Sequence[Span], taken: Sequence[Span]) -> list[Span]:
    """和同一个视频已经剪好的几段错开，画面不重复：重叠的那头让出来；中间被占掉的留长的那半；整段都剪过的不要。
    本来就短、没和谁重叠的照留：一个镜头常常不到一秒。"""
    out = []
    for a, b in spans:
        whole = (a, b)
        for x, y in taken:
            if y <= a or x >= b:
                continue
            a, b = (y, b) if b - y >= x - a else (a, x)
            if b - a < SHORTEST:
                break
        if (a, b) == whole or b - a >= SHORTEST:
            out.append((a, b))
    return out


def _off_a_clause(t: float, listen: Listen, forward: bool) -> float:
    """让到别人那段的边上，又正好切在一小句中间：再往自己这边让到这小句的边上。"""
    for u in listen(max(0.0, t - AROUND), t + AROUND):
        if u["start"] + INSIDE * 2 < t < u["end"] - INSIDE * 2:
            return float(u["end"] if forward else u["start"])
    return t


def _from_first(t: float, listen: Listen) -> float:
    """从列举的后面几条（「第二，…」）讲起的：往前带到头一条，连同引出它的那句；前面听不到头一条就不动。"""
    clauses = listen(max(0.0, t - AROUND), t + AROUND)
    units = condense.units(clauses)
    here = next((k for k, u in enumerate(units) if u["end"] - INSIDE > t + BREATH), None)
    if here is None or not _LATER.match(units[here]["text"].strip()):
        return t
    for k in range(here - 1, -1, -1):
        if _FIRST.match(units[k]["text"].strip()):
            if k and _INTRO.search(units[k - 1]["text"]):
                k -= 1
                # 引子前面用逗号连着别的话：只从引子那一小句讲起
                intro = [c for c in clauses if units[k]["start"] <= c["start"] < units[k]["end"] and _INTRO.search(c["text"])]
                return float(max(0.0, (intro[-1] if intro else units[k])["start"] - BREATH))
            return float(max(0.0, units[k]["start"] - BREATH))
    return t


def _to_answer(t: float, listen: Listen) -> float:
    """停在成对关联词的前半句（「非但没有解决，」）：把后半句带上；后半句隔得远就不动。"""
    said = listen(max(0.0, t - AROUND), t + AROUND)
    here = next((k for k in range(len(said) - 1, -1, -1) if said[k]["start"] + INSIDE < t), None)
    if here is None or here + 1 >= len(said) or said[here]["end"] > t + BREATH + INSIDE:
        return t
    for first, second in _PAIRS:
        if first.search(said[here]["text"]) and not second.search(first.split(said[here]["text"])[-1]):
            after = said[here + 1]
            return float(after["end"] + BREATH) if after["start"] - said[here]["end"] <= NEAR else t
    return t


SPOKEN = 0.6  # 这一段里说话占到这么多，内容就靠话讲：两头要按整句话算


def align_spoken(clips: Sequence[Span], duration: float, listen: Listen, taken: Sequence[Span] = ()) -> list[Span]:
    """按画面量准了起止的几段：靠说话讲内容的才挪到整句话边上，主要看画面的一秒不动。"""
    out: list[Span] = []
    for k, (a, b) in enumerate(clips):
        said = sum(min(u["end"], b) - max(u["start"], a) for u in listen(a, b))
        if said < SPOKEN * (b - a):
            out.append((a, b))
            continue
        # 开头正好落在一小句的边上：就从这里讲起，不为逗号连着的上文往前带
        kept = any(abs(u["start"] - a) <= INSIDE * 2 for u in listen(max(0.0, a - AROUND), a + AROUND))
        out += align([(a, b)], duration, listen, [*taken, *out, *clips[k + 1:]], keep_start=kept)
    return out


def align(clips: Sequence[Span], duration: float, listen: Listen, taken: Sequence[Span] = (),
          keep_start: bool = False) -> list[Span]:
    """每段的开头挪到那句话的开头、结尾挪到那句话说完；没人说话的地方不动；
    从「第二」讲起的带上「第一」，停在「非但…」的带上后半句。
    taken 是同一个视频已经剪好的几段：往外挪也不挪进去。keep_start：开头已经对，只在从「第二」讲起时才动。"""
    out: list[Span] = []
    for a, b in clips:
        head = _cut_sentence(a, listen) if a > 0 and not keep_start else None
        tail = _cut_sentence(b, listen) if b < duration else None
        start = a if head is None else head["end"] if head["end"] - a <= NEAR else head["start"] - BREATH
        end = b if tail is None else tail["start"] if b - tail["start"] <= NEAR else tail["end"] + BREATH
        start, end = _from_first(max(0.0, start), listen), min(duration, _to_answer(end, listen))
        if end <= start:
            start, end = a, b
        for lo, hi in apart([(start, end)], [*taken, *out]):
            lo = _off_a_clause(lo, listen, True) if lo != start else lo
            hi = _off_a_clause(hi, listen, False) if hi != end else hi
            if hi - lo >= SHORTEST:
                out.append((round(lo, 3), round(hi, 3)))
    return out
