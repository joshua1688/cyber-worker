"""一款牌的规则 ↔ 规则本里的几行（engine/rulebook）：给你看、你改了照着打。"""

from __future__ import annotations

from dataclasses import replace

from ...rulebook import rule, value_of
from ..deck import words
from .base import KIND_WORDS, KINDS, RuleSet

JOKERS = (16, 17)
ALWAYS = ("single", "pair")  # 这两种关不掉：关了就没法出牌


def goal_of(rules: RuleSet) -> str:
    text = "先把手里的牌出完的赢"
    if rules.team_of_first:
        text += "；地主一伙，另外两家一伙"
    return text


def order_of(rules: RuleSet) -> str:
    ranks = sorted(set(rules.deck))
    if len(ranks) < 4:
        return ""
    head, tail = words(tuple(ranks[:1])), words(tuple(ranks[-4:])).replace(" ", "、")
    return f"{head} 最小 … {tail}"


def possible(rules: RuleSet) -> list[str]:
    """这副牌里出得了的牌型（没有王就没有王炸）。"""
    has_jokers = all(j in rules.deck for j in JOKERS)
    return [k for k in KINDS if k != "rocket" or has_jokers]


def entries_of(rules: RuleSet) -> list[dict]:
    rows = [rule("goal", "怎么赢", "text", goal_of(rules)),
            rule("kinds", "能出的牌型", "choices",
                 {KIND_WORDS[k]: k in rules.kinds for k in possible(rules)}, fixed=[KIND_WORDS[k] for k in ALWAYS]),
            rule("straight_min", "顺子", "number", rules.straight_min, unit="张起"),
            rule("must_beat", "压得过必须压", "switch", rules.must_beat, on_text="要压", off_text="不用，可以不要"),
            rule("alarm_single", "下家只剩一张", "switch", rules.alarm_single,
                 on_text="出单张只能出最大的", off_text="随便出")]
    if order := order_of(rules):
        rows.append(rule("order", "大小", "text", order))
    return rows


def apply(rules: RuleSet, entries: list[dict]) -> RuleSet:
    """规则本里现在的样子（你改过的、游戏拒过的）→ 出牌用的规则。说明类的几行（怎么赢、大小）只给人和模型看。"""
    if not entries:
        return rules
    by_word = {w: k for k, w in KIND_WORDS.items()}
    on = value_of(entries, "kinds") or {}
    kinds = tuple(k for k in rules.kinds if on.get(KIND_WORDS.get(k, ""), True))
    kinds += tuple(by_word[w] for w, yes in on.items() if yes and w in by_word and by_word[w] not in kinds)
    kinds = tuple(k for k in KINDS if k in kinds or k in ALWAYS)
    return replace(rules, kinds=kinds,
                   straight_min=int(value_of(entries, "straight_min", rules.straight_min)),
                   must_beat=bool(value_of(entries, "must_beat", rules.must_beat)),
                   alarm_single=bool(value_of(entries, "alarm_single", rules.alarm_single)))
