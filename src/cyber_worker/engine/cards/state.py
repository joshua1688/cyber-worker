"""比大小、出完牌赢这类牌的局面：实现回合制统一接口（engine/turnbased/api.State）。

一份 RuleSet 就是一款游戏；搜索、限时这些都不在这里，在 turnbased 里所有游戏共用。
座位按出牌顺序编号（下家 = 座位 + 1）。动作是一手牌（Combo），None = 不要。
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from ..turnbased.api import TERMINAL
from . import policy
from .deck import Hand, minus
from .rules.base import Combo, RuleSet, answers


@dataclass(frozen=True)
class CardState:
    rules: RuleSet
    me: int  # 从谁的眼睛看（看得到谁的牌）
    hands: tuple[Hand | None, ...]  # 每家的牌；看不到的是 None（补全后都有）
    counts: tuple[int, ...]  # 每家还剩几张
    turn: int
    last: Combo | None = None
    last_by: int | None = None
    first: int = 0  # 单独一伙的座位（地主）
    played: Hand = ()
    known: dict[int, Hand] = field(default_factory=dict)  # 知道在谁手里的牌（亮出的底牌）

    @property
    def players(self) -> int:
        return self.rules.players

    # ---------- 接口 ----------

    def current_player(self) -> int:
        return TERMINAL if self.is_terminal() else self.turn

    def is_terminal(self) -> bool:
        return 0 in self.counts

    def returns(self) -> Sequence[float]:
        n = self.players
        winner = self.counts.index(0) if 0 in self.counts else min(range(n), key=lambda s: self.counts[s])
        return [1.0 if self.rules.teammates(s, winner, self.first) else 0.0 for s in range(n)]

    def legal_actions(self) -> list[Combo | None]:
        hand = self.hands[self.turn]
        if hand is None:
            raise ValueError("看不到这一家的牌：先 determinize")
        got: list[Combo | None] = [*answers(hand, self.last, self.rules)]
        if self.last is not None and not (self.rules.must_beat and got):
            got.append(None)
        nxt = (self.turn + 1) % self.players
        if self.rules.alarm_single and self.counts[nxt] == 1:  # 下家报单：出单张只能出最大的
            singles = [c for c in got if c is not None and c.kind == "single"]
            if singles:
                top = max(c.main for c in singles)
                got = [c for c in got if c is None or c.kind != "single" or c.main == top]
        return got

    def child(self, action: Combo | None) -> CardState:
        hands, counts = list(self.hands), list(self.counts)
        last, last_by, played = self.last, self.last_by, self.played
        if action is not None:
            hand = hands[self.turn]
            hands[self.turn] = minus(hand, action.cards) if hand is not None else None
            counts[self.turn] = max(0, counts[self.turn] - len(action.cards))
            last, last_by, played = action, self.turn, played + action.cards
        turn = (self.turn + 1) % self.players
        if last_by == turn:  # 一圈都不要：回到出牌的人，自己先出
            last, last_by = None, None
        return replace(self, hands=tuple(hands), counts=tuple(counts), turn=turn, last=last, last_by=last_by,
                       played=played)

    def unseen(self) -> Hand:
        """别人手里可能有的牌：整副减我的、减出过的、减已知在谁手里的。"""
        left = minus(self.rules.deck, self.hands[self.me] or ())
        left = minus(left, self.played)
        for cards in self.known.values():
            left = minus(left, cards)
        return left

    def determinize(self, rng: random.Random) -> CardState:
        """随机猜一种分法：已知的先放回原主，剩下按张数随机发。认错导致张数对不上时能发多少发多少。"""
        if all(h is not None for h in self.hands):
            return self
        pool = list(self.unseen())
        rng.shuffle(pool)
        hands: list[Hand | None] = []
        for seat, hand in enumerate(self.hands):
            if hand is not None:
                hands.append(hand)
                continue
            mine = list(self.known.get(seat, ()))
            need = max(0, self.counts[seat] - len(mine))
            mine += pool[:need]
            del pool[:need]
            hands.append(tuple(sorted(mine)))
        return replace(self, hands=tuple(hands), counts=tuple(len(h or ()) for h in hands))

    def rollout_action(self, rng: random.Random) -> Combo | None:
        hand = self.hands[self.turn] or ()
        n, turn = self.players, self.turn
        rivals = [s for s in range(n) if not self.rules.teammates(s, turn, self.first) and self.counts[s]]
        danger = any(self.counts[s] <= policy.DANGER for s in rivals)
        if self.last is None:
            nxt = (turn + 1) % n
            return policy.lead(hand, self.rules, rng, danger and self.counts[nxt] <= policy.DANGER)
        mate = self.last_by is not None and self.rules.teammates(self.last_by, turn, self.first)
        return policy.follow(hand, self.last, self.rules, mate, danger, rng)

    def candidates(self, limit: int) -> list[Combo | None]:
        """动作太多时：快速策略喜欢的在前，「不要」一定留着。"""
        moves = self.legal_actions()
        whole: list[Combo | None] = [m for m in moves if m is not None and len(m.cards) == self.counts[self.turn]]
        if whole:  # 一把出完就不用比了
            return whole[:1]
        if len(moves) <= limit:
            return moves
        cnt = Counter(self.hands[self.turn] or ())
        real = sorted((m for m in moves if m is not None), key=lambda c: (policy.breaks(c, cnt), -len(c.cards), c.main))
        keep: list[Combo | None] = [*real[:limit - 1]]
        if None in moves:
            keep.append(None)
        return keep
