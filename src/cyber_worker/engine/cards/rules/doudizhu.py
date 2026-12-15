"""斗地主：三个人，一副 54 张，地主 20 张（17 + 3 张底牌）对两个农民各 17 张。"""

from ..deck import BIG_JOKER, SMALL_JOKER
from .base import KINDS, RuleSet

DECK = tuple(sorted([r for r in range(3, 16) for _ in range(4)] + [SMALL_JOKER, BIG_JOKER]))

RULES = RuleSet(
    name="斗地主",
    players=3,
    deck=DECK,
    hand_size=17,
    kinds=KINDS,
    straight_min=5,
    pair_chain_min=3,
    plane_min=2,
    team_of_first=True,
    note=("三个人，地主（座位 0）一伙，两个农民一伙；地主多拿 3 张底牌，先出。"
          "牌型：单张、对子、三张、三带一、三带一对、顺子（5 张起）、连对（3 对起）、飞机（可带单或带对）、"
          "四带二、炸弹、王炸。2 和王不能连。同牌型同张数比大小，炸弹压一切，王炸最大。压不过可以不要。"),
)
