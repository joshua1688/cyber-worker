"""快速出牌策略（rollout policy）：搜索往下模拟时每家怎么出，也是时间来不及时的兜底。

先出：一把能出完就出完；否则出带走最小那张牌的最长牌型（顺子 / 连对 / 飞机优先），不拆炸弹。
跟牌：队友出的不压；用最小的、不拆炸弹的压；压不过时，对手快出完了才用炸弹。
"""

from __future__ import annotations

import random
from collections import Counter

from .deck import Hand
from .rules.base import Combo, RuleSet, answers, classify

BOMBS = ("bomb", "rocket")
DANGER = 4  # 对手剩这么几张以内算快出完了：舍得用炸弹、单张出大的


def breaks(c: Combo, cnt: Counter[int]) -> int:
    """出这手会拆掉几组更大的组合（炸弹、对子、三张）：拆得越多越亏。"""
    hurt = 0
    used = Counter(c.cards)
    for r, n in used.items():
        have = cnt[r]
        if have == 4 and n < 4 and c.kind not in ("four_two_singles", "four_two_pairs"):
            hurt += 3
        elif have > n:
            hurt += 1
    return hurt


def lead(hand: Hand, rules: RuleSet, rng: random.Random | None = None, danger: bool = False) -> Combo:
    whole = classify(hand, rules, ending=True)
    if whole is not None:
        return whole
    opts = [c for c in answers(hand, None, rules) if c.kind not in BOMBS] or answers(hand, None, rules)
    cnt = Counter(hand)
    low = min(hand)

    def key(c: Combo):
        takes_low = low in c.cards
        return (not takes_low, breaks(c, cnt), -len(c.cards), c.main)

    if danger:  # 对手快出完了：别出小单张给他接，出成组的或大的
        grouped = [c for c in opts if len(c.cards) > 1]
        if grouped:
            opts = grouped
        else:
            return max(opts, key=lambda c: c.main)
    best = sorted(opts, key=key)
    if rng is not None and len(best) > 1 and rng.random() < 0.15:
        return best[1]
    return best[0]


def follow(hand: Hand, last: Combo, rules: RuleSet, mate_played: bool, danger: bool,
           rng: random.Random | None = None) -> Combo | None:
    """跟牌；None = 不要。must_beat 的规则下压得过就一定压。"""
    can = answers(hand, last, rules)
    if not can:
        return None
    whole = [c for c in can if len(c.cards) == len(hand)]
    if whole:
        return whole[0]
    cnt = Counter(hand)
    plain = [c for c in can if c.kind not in BOMBS]
    if mate_played and not rules.must_beat:
        return None
    if plain:
        if rules.alarm_single and last.kind == "single" and danger:
            return max(plain, key=lambda c: c.main)
        best = min(plain, key=lambda c: (breaks(c, cnt), c.main))
        if not rules.must_beat and not danger and breaks(best, cnt) >= 3 and rng is not None and rng.random() < 0.7:
            return None  # 要拆炸弹才压得过：多半先忍着
        return best
    if rules.must_beat or danger or (rng is not None and rng.random() < 0.2):
        return min(can, key=lambda c: (c.kind == "rocket", c.main))
    return None
