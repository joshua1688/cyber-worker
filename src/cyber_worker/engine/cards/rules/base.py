"""比大小、出完牌赢这类牌（climbing / shedding games）的统一规则格式和判定。

一款游戏 = 一份 RuleSet（纯数据，能存成 JSON、能给模型写）：几个人、牌堆、每人几张、允许哪些牌型、
顺子最短几张、能不能带、炸弹、能不能不要、谁和谁一伙。判定（这几张是什么牌型、压不压得过、
现在能出什么）对所有 RuleSet 是同一套代码。
"""

from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import asdict, dataclass, fields

from ..deck import BIG_JOKER, SMALL_JOKER, Hand

KINDS = (
    "single", "pair", "triple", "triple_single", "triple_pair",
    "straight", "pair_chain", "plane", "plane_singles", "plane_pairs",
    "four_two_singles", "four_two_pairs", "bomb", "rocket",
)
KIND_WORDS = {
    "single": "单张", "pair": "对子", "triple": "三张", "triple_single": "三带一", "triple_pair": "三带二",
    "straight": "顺子", "pair_chain": "连对", "plane": "飞机", "plane_singles": "飞机带单",
    "plane_pairs": "飞机带对", "four_two_singles": "四带二", "four_two_pairs": "四带两对",
    "bomb": "炸弹", "rocket": "王炸",
}
WINGS_MAX = 24  # 带的牌组合太多时只留前几种（从小的带起）


@dataclass(frozen=True)
class Combo:
    """一手牌：牌型、主牌点数（比大小看它）、几节（顺子几张、连对几对、飞机几个三张）、具体出哪些点数。"""

    kind: str
    main: int
    chain: int
    cards: Hand

    def __str__(self) -> str:
        from ..deck import words
        return f"{KIND_WORDS.get(self.kind, self.kind)} {words(self.cards)}"


@dataclass
class RuleSet:
    """一款牌的规则。默认值是最常见的说法。"""

    name: str
    players: int = 3
    deck: Hand = ()  # 整副牌的点数（去掉哪些牌就少哪些）
    hand_size: int = 17
    kinds: tuple[str, ...] = KINDS
    straight_min: int = 5
    pair_chain_min: int = 3
    plane_min: int = 2
    chain_top: int = 14  # 顺子、连对、飞机最大到几（A）；2 和王不能连
    must_beat: bool = False  # 压得过就必须压（跑得快）
    short_wings_at_end: bool = False  # 最后一手三张 / 飞机可以少带
    alarm_single: bool = False  # 下家只剩一张时，出单张必须出最大的（报单）
    bomb_beats_all: bool = True
    team_of_first: bool = False  # 一个人对两个人（地主 vs 农民）：seat 0 自己一伙，其余一伙
    note: str = ""  # 写给人看的规则说明

    def to_json(self) -> dict:
        d = asdict(self)
        d["deck"], d["kinds"] = list(self.deck), list(self.kinds)
        return d

    @classmethod
    def from_json(cls, d: dict) -> RuleSet:
        known = {f.name for f in fields(cls)}
        d = {k: v for k, v in d.items() if k in known}
        d["deck"] = tuple(sorted(d.get("deck") or ()))
        d["kinds"] = tuple(k for k in d.get("kinds") or KINDS if k in KINDS)
        return cls(**d)

    def allows(self, kind: str) -> bool:
        return kind in self.kinds

    def teammates(self, a: int, b: int, first: int = 0) -> bool:
        """a、b 是不是一伙。first = 单独一伙的那个座位（地主）。"""
        if a == b:
            return True
        return self.team_of_first and a != first and b != first


# ---------- 认牌型 ----------

def _run(ranks: list[int], top: int) -> bool:
    return bool(ranks) and ranks[-1] <= top and all(b - a == 1 for a, b in itertools.pairwise(ranks))


def classify(cards: Hand, rules: RuleSet, ending: bool = False) -> Combo | None:
    """这几张是哪种牌型；不是能出的牌型 None。ending = 出完就没牌了（少带的说法用）。"""
    cards = tuple(sorted(cards))
    n = len(cards)
    if not n:
        return None
    cnt = Counter(cards)
    ranks = sorted(cnt)
    found: list[Combo] = []

    def add(kind: str, main: int, chain: int = 1) -> None:
        if rules.allows(kind):
            found.append(Combo(kind, main, chain, cards))

    if n == 2 and cnt[SMALL_JOKER] == 1 and cnt[BIG_JOKER] == 1:
        add("rocket", BIG_JOKER)
    if len(ranks) == 1:
        add({1: "single", 2: "pair", 3: "triple", 4: "bomb"}.get(n, ""), ranks[0])
    shape = sorted(cnt.values(), reverse=True)
    if n == 4 and shape == [3, 1]:
        add("triple_single", _rank_with(cnt, 3))
    if n == 5 and shape == [3, 2]:
        add("triple_pair", _rank_with(cnt, 3))
    if n in (6, 8) and 4 in shape:
        four = _rank_with(cnt, 4)
        rest = [c for r, c in cnt.items() if r != four]
        if n == 6:
            add("four_two_singles", four)
        elif sorted(rest) == [2, 2] or rest == [4]:
            add("four_two_pairs", four)
    if n >= rules.straight_min and all(c == 1 for c in cnt.values()) and _run(ranks, rules.chain_top):
        add("straight", ranks[-1], n)
    if n >= 2 * rules.pair_chain_min and all(c == 2 for c in cnt.values()) and _run(ranks, rules.chain_top):
        add("pair_chain", ranks[-1], n // 2)
    _planes(cnt, n, rules, ending, add)
    if ending and rules.short_wings_at_end and 3 <= n <= 4 and shape[0] == 3:
        add("triple_pair", _rank_with(cnt, 3))  # 最后一手三带一 / 三张当三带二出
    if not found:
        return None
    return max(found, key=lambda c: KINDS.index(c.kind) if c.kind in ("bomb", "rocket") else -c.chain)


def _rank_with(cnt: Counter[int], times: int) -> int:
    return max(r for r, c in cnt.items() if c >= times)


def _planes(cnt: Counter[int], n: int, rules: RuleSet, ending: bool, add) -> None:
    trip = sorted(r for r, c in cnt.items() if c >= 3 and r <= rules.chain_top)
    for i in range(len(trip)):
        for j in range(len(trip), i, -1):
            run = trip[i:j]
            k = len(run)
            if k < rules.plane_min or not _run(run, rules.chain_top):
                continue
            rest = Counter(cnt)
            for r in run:
                rest[r] -= 3
            left = sum(rest.values())
            if left == 0:
                add("plane", run[-1], k)
            elif left == k:
                add("plane_singles", run[-1], k)
            elif ((left == 2 * k and all(c % 2 == 0 for c in rest.values() if c))
                  or (ending and rules.short_wings_at_end and left < 2 * k)):
                add("plane_pairs", run[-1], k)


def beats(a: Combo, b: Combo | None, rules: RuleSet) -> bool:
    """a 压不压得过 b（b 为空 = 自己先出，什么都行）。"""
    if b is None:
        return True
    if a.kind == "rocket":
        return b.kind != "rocket"
    if b.kind == "rocket":
        return False
    if a.kind == "bomb" and b.kind != "bomb":
        return rules.bomb_beats_all
    short = b.kind in ("triple_pair", "plane_pairs") and rules.short_wings_at_end  # 最后少带的那手照样比主牌
    if a.kind != b.kind or a.chain != b.chain or (len(a.cards) != len(b.cards) and not short):
        return False
    return a.main > b.main


# ---------- 列出能出的 ----------

def options(hand: Hand, rules: RuleSet) -> list[Combo]:
    """这手牌现在能组出的所有牌型（带的牌太多种时只留从小带起的几种）。"""
    cnt = Counter(hand)
    ranks = sorted(cnt)
    out: dict[tuple[str, Hand], Combo] = {}

    def put(kind: str, main: int, chain: int, cards) -> None:
        if rules.allows(kind):
            cards = tuple(sorted(cards))
            out.setdefault((kind, cards), Combo(kind, main, chain, cards))

    for r in ranks:
        c = cnt[r]
        put("single", r, 1, [r])
        if c >= 2:
            put("pair", r, 1, [r, r])
        if c >= 3:
            put("triple", r, 1, [r] * 3)
            for w in _wings(cnt, [r], 1, 1):
                put("triple_single", r, 1, [r] * 3 + w)
            for w in _wings(cnt, [r], 1, 2):
                put("triple_pair", r, 1, [r] * 3 + w)
        if c == 4:
            put("bomb", r, 1, [r] * 4)
            for w in _wings(cnt, [r], 2, 1, four=True):
                put("four_two_singles", r, 1, [r] * 4 + w)
            for w in _wings(cnt, [r], 2, 2, four=True):
                put("four_two_pairs", r, 1, [r] * 4 + w)
    if cnt[SMALL_JOKER] and cnt[BIG_JOKER]:
        put("rocket", BIG_JOKER, 1, [SMALL_JOKER, BIG_JOKER])
    for need, kind, least in ((1, "straight", rules.straight_min), (2, "pair_chain", rules.pair_chain_min),
                              (3, "plane", rules.plane_min)):
        for run in _runs([r for r in ranks if cnt[r] >= need and r <= rules.chain_top], least):
            put(kind, run[-1], len(run), [r for r in run for _ in range(need)])
            if need == 3:
                k = len(run)
                for w in _wings(cnt, run, k, 1):
                    put("plane_singles", run[-1], k, [r for r in run for _ in range(3)] + w)
                for w in _wings(cnt, run, k, 2):
                    put("plane_pairs", run[-1], k, [r for r in run for _ in range(3)] + w)
    return list(out.values())


def _runs(ranks: list[int], least: int):
    for i in range(len(ranks)):
        for j in range(i + least, len(ranks) + 1):
            run = ranks[i:j]
            if not _run(run, 99):
                break
            yield run


def _wings(cnt: Counter[int], body: list[int], k: int, size: int, four: bool = False):
    """带的牌：k 份，每份 size 张（单 / 对），不带主体里的点数；从小的带起，最多 WINGS_MAX 种。"""
    pool = []
    for r in sorted(cnt):
        if r in body:
            continue
        pool += [r] * (cnt[r] // size)
    seen, got = set(), 0
    for pick in itertools.combinations(pool, k):
        if pick in seen:
            continue
        if size == 1 and SMALL_JOKER in pick and BIG_JOKER in pick:
            continue  # 带一对王不算带单
        seen.add(pick)
        yield [r for r in pick for _ in range(size)]
        got += 1
        if got >= WINGS_MAX:
            return


def answers(hand: Hand, last: Combo | None, rules: RuleSet) -> list[Combo]:
    """现在能出的（先出时全部，跟时只算压得过的）。不含「不要」。"""
    got = options(hand, rules)
    whole = classify(hand, rules, ending=True)
    if whole is not None and whole not in got:  # 一把出完（最后少带的说法只在这时成立）
        got.append(whole)
    if last is None:
        return got
    return [c for c in got if beats(c, last, rules)]
