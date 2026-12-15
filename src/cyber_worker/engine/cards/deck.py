"""牌：点数用整数比大小，花色只给认牌、点牌用。

点数 3…10 原样，J=11 Q=12 K=13 A=14 2=15 小王=16 大王=17。
一手牌只看点数时是排好序的元组（multiset），比 Counter 快、能当字典键。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

J, Q, K, A, TWO, SMALL_JOKER, BIG_JOKER = 11, 12, 13, 14, 15, 16, 17
NAMES = {J: "J", Q: "Q", K: "K", A: "A", TWO: "2", SMALL_JOKER: "小王", BIG_JOKER: "大王"}
SUITS = ("♠", "♥", "♣", "♦")
_ALIASES = {"10": 10, "T": 10, "J": J, "Q": Q, "K": K, "A": A, "1": A, "2": TWO,
            "小王": SMALL_JOKER, "小鬼": SMALL_JOKER, "大王": BIG_JOKER, "大鬼": BIG_JOKER,
            "JOKER": BIG_JOKER}

Hand = tuple[int, ...]


@dataclass(frozen=True)
class Card:
    """桌上一张牌：点数、花色（王没有）。"""

    rank: int
    suit: str = ""

    def __str__(self) -> str:
        return f"{self.suit}{name(self.rank)}"


def name(rank: int) -> str:
    return NAMES.get(rank, str(rank))


def rank_of(text: str) -> int | None:
    """「Q」「10」「小王」→ 点数；认不出 None。"""
    t = text.strip().upper()
    if t in _ALIASES:
        return _ALIASES[t]
    if t.isdigit() and 3 <= int(t) <= 10:
        return int(t)
    return None


def parse(text: str) -> Card | None:
    """「♠8」「♥10」「大王」「8」→ Card。"""
    t = text.strip()
    suit = t[0] if t[:1] in SUITS else ""
    rank = rank_of(t[1:] if suit else t)
    return Card(rank, suit) if rank is not None else None


def hand_of(ranks) -> Hand:
    return tuple(sorted(ranks))


def counts(hand: Hand) -> Counter[int]:
    return Counter(hand)


def minus(hand: Hand, cards: Hand) -> Hand:
    """从一手牌里拿掉几张（按点数）。拿不掉的（认错了）忽略。"""
    left = list(hand)
    for r in cards:
        if r in left:
            left.remove(r)
    return tuple(left)


def words(hand: Hand) -> str:
    return " ".join(name(r) for r in sorted(hand))
