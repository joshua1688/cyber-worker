"""跑得快（经典 16 张）：三个人各打各的，去掉大小王、三张 2 和一张 A，每人 16 张；压得过必须压。"""

from .base import RuleSet

_KINDS = ("single", "pair", "triple_pair", "straight", "pair_chain", "plane_pairs", "bomb")
DECK = tuple(sorted([r for r in range(3, 14) for _ in range(4)] + [14] * 3 + [15]))

RULES = RuleSet(
    name="跑得快",
    players=3,
    deck=DECK,
    hand_size=16,
    kinds=_KINDS,
    straight_min=5,
    pair_chain_min=2,
    plane_min=2,
    must_beat=True,
    short_wings_at_end=True,
    alarm_single=True,
    note=("三个人各打各的，每人 16 张（没有大小王，2 只有一张，A 三张）。"
          "牌型：单张、对子、连对（2 对起）、三带二、顺子（5 张起）、飞机带对、炸弹；最后一手三张可以少带。"
          "压得过必须压；下家只剩一张时出单张要出最大的。"),
)
