"""出牌：把「轮到我时我知道的」变成一个局面（CardState），交给所有回合制游戏共用的搜索（engine/turnbased）。"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..turnbased import search as turns
from .deck import Hand
from .rules.base import Combo, RuleSet, beats
from .state import CardState


@dataclass
class View:
    """轮到我时我知道的一切。座位按出牌顺序编号（下家 = me + 1）。"""

    rules: RuleSet
    me: int
    hand: Hand
    counts: list[int]  # 每家还剩几张（我的那格以 hand 为准）
    last: Combo | None = None  # 要压的那手；None = 我先出
    last_by: int | None = None
    played: Hand = ()  # 已经出过的所有牌
    known: dict[int, Hand] = field(default_factory=dict)  # 知道在谁手里的牌（地主亮出的底牌）
    first: int = 0  # 单独一伙的座位（地主）；不分伙的游戏不用


@dataclass
class Choice:
    combo: Combo | None  # None = 不要
    win: float  # 估的赢面 0~1
    tries: int  # 一共模拟了几局
    why: str


def state_of(v: View) -> CardState:
    counts = list(v.counts)
    counts[v.me] = len(v.hand)
    hands: list[Hand | None] = [None] * v.rules.players
    hands[v.me] = tuple(sorted(v.hand))
    return CardState(v.rules, v.me, tuple(hands), tuple(counts), v.me, v.last, v.last_by, v.first,
                     tuple(v.played), dict(v.known))


def unseen(v: View) -> Hand:
    return state_of(v).unseen()


def deal(v: View, rng: random.Random) -> list[Hand]:
    return [h or () for h in state_of(v).determinize(rng).hands]


def legal(v: View) -> list[Combo | None]:
    """现在能出的；能不要时加一个 None。"""
    return state_of(v).legal_actions()


def decide(v: View, seconds: float = 2.0, rng: random.Random | None = None) -> Choice:
    """在 seconds 秒内挑一手。"""
    s = state_of(v)
    if not s.legal_actions():
        return Choice(None, 0.0, 0, "没有能出的")
    got = turns.decide(s, seconds, rng)
    combo = got.action if isinstance(got.action, Combo) else None
    if combo is not None and len(combo.cards) == len(v.hand):
        return Choice(combo, 1.0, got.tries, "一把出完")
    return Choice(combo, got.value, got.tries, got.why.replace("这样做", "这样出"))


def valid(play: Combo | None, v: View) -> bool:
    """这一手在规则上能不能出（给认牌 / 外面传来的出法做检查）。"""
    if play is None:
        return v.last is not None
    return beats(play, v.last, v.rules)
