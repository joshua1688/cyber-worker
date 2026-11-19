"""前向模型接口（forward model）与在它上面做的通用短程搜索。任何游戏只要给出这三样就能用同一套护盾和技能：
  actions(s) → 这个局面下能做的动作（含「不动」）
  step(s, a) → (下一局面, 这一步得分, 是否终止)，不改原局面
  idle       → 「不动」是哪个动作（几个动作一样好时选它：多余的操作只会多出风险）；没有「不动」的游戏为 None
各玩法大类的模板（genre/templates）都满足这个接口。
"""
from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any, Protocol


class ForwardModel(Protocol):
    idle: Any

    def actions(self, s) -> list: ...

    def step(self, s, a) -> tuple[Any, float, bool]: ...


def returns(fm: ForwardModel, s, depth: int, leaf: Callable[[Any], float] | None = None,
            gamma: float = 0.9, reward: Callable[[float], float] | None = None) -> dict[Any, float]:
    """每个第一步动作往前 depth 步能拿到的最好折扣回报（每步得分 reward(r) + 末端价值 leaf）；途中终止 = -inf。
    reward：把原始得分换成和 leaf 同一尺度（默认原样）。"""
    rew = reward or (lambda r: r)
    def go(x, d: int, t: int) -> float:
        acts = list(fm.actions(x)) if d else []
        if not acts:                                       # 到了视野尽头，或后面还不知道（下一块没出来）：看末端价值
            return (leaf(x) if leaf else 0.0) * gamma ** t
        top = -math.inf
        for a in acts:
            n, r, dead = fm.step(x, a)
            if not dead:
                top = max(top, rew(r) * gamma ** t + go(n, d - 1, t + 1))
        return top
    out = {}
    for a in fm.actions(s):
        n, r, dead = fm.step(s, a)
        out[a] = -math.inf if dead else rew(r) + go(n, depth - 1, 1)
    return out


def survives(fm: ForwardModel, s, depth: int) -> bool:
    """存在一串动作能在 depth 步内都不终止（存在性搜索：找到一条就停）。"""
    acts = list(fm.actions(s)) if depth > 0 else []
    if not acts:                                           # 视野尽头或后面还不知道：证明不了会终止，算活
        return True
    for a in acts:
        n, _, dead = fm.step(s, a)
        if not dead and survives(fm, n, depth - 1):
            return True
    return False


def pick(scores: dict, allowed: list, idle) -> Any:
    """allowed 里分最高的；「不动」和最高分一样好时选「不动」。"""
    top = max(scores.get(a, -math.inf) for a in allowed)
    if idle in allowed and scores.get(idle, -math.inf) >= top - 1e-9:
        return idle
    return max(allowed, key=lambda a: scores.get(a, -math.inf))
