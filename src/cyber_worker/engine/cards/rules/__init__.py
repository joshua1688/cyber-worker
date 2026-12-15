"""每款牌一份规则（RuleSet）；没写过的游戏由模型照同一格式写一份（engine/cards/rules/base.py）。"""

from . import doudizhu, paodekuai
from .base import Combo, RuleSet, answers, beats, classify, options

BUILT_IN = {r.name: r for r in (doudizhu.RULES, paodekuai.RULES)}
ALIASES = {"斗地主": "斗地主", "跑得快": "跑得快"}


def known(program: str) -> RuleSet | None:
    """程序名里认得出是哪款：「单机斗地主单机版」→ 斗地主。"""
    for word, rules in ALIASES.items():
        if word in program:
            return BUILT_IN[rules]
    return None


__all__ = ["BUILT_IN", "Combo", "RuleSet", "answers", "beats", "classify", "known", "options"]
