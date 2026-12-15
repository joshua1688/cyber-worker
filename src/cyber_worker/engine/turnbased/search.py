"""通用的回合制搜索：信息不完全时的蒙特卡洛（determinized Monte Carlo + 根节点 UCB1），随时能停。

每一轮：把看不到的信息随机补全一次（State.determinize），挑一个候选动作（UCB1），按快速走法模拟到底，
记下这一方得了多少分。到点（seconds）就交出平均得分最高的那个。只认 api.State，不认具体游戏。
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass

from .api import State

EXPLORE = 1.2  # UCB1 的探索系数
MIN_TRIES = 3  # 每个候选至少模拟几次才比
ROLLOUT_LIMIT = 400  # 模拟最多走几步（没走完按当时的 returns 算）
CANDIDATES = 30  # 候选最多看几个


@dataclass
class Choice:
    action: Hashable
    value: float  # 估的得分 0~1（赢面）
    tries: int  # 一共模拟了几次
    why: str  # 给人看的一句


def rollout(state: State, rng: random.Random, limit: int = ROLLOUT_LIMIT) -> State:
    for _ in range(limit):
        if state.is_terminal():
            break
        state = state.child(state.rollout_action(rng))
    return state


def candidates(state: State) -> list[Hashable]:
    pick: Callable[[int], list[Hashable]] | None = getattr(state, "candidates", None)
    if pick is not None:
        return list(pick(CANDIDATES))
    return list(state.legal_actions())[:CANDIDATES]


def decide(state: State, seconds: float, rng: random.Random | None = None,
           now: Callable[[], float] = time.monotonic) -> Choice:
    """在 seconds 秒内挑一个动作（至少每个候选模拟 MIN_TRIES 次；再慢也不超过两倍时间）。"""
    rng = rng or random.Random()
    me = state.current_player()
    moves = candidates(state)
    if not moves:
        raise ValueError("没有能做的动作")
    if len(moves) == 1:
        return Choice(moves[0], 0.5, 0, "只有这一种做法")
    wins = [0.0] * len(moves)
    tries = [0] * len(moves)
    total = 0
    start = now()
    end = start + max(0.0, seconds)
    floor = len(moves) * MIN_TRIES
    while total < floor or now() < end:
        if total >= floor and now() > end + seconds:
            break
        if total < floor:
            i = total % len(moves)
        else:
            i = max(range(len(moves)), key=lambda k: wins[k] / tries[k]
                    + EXPLORE * math.sqrt(math.log(total) / tries[k]))
        world = state.determinize(rng).child(moves[i])
        wins[i] += rollout(world, rng).returns()[me]
        tries[i] += 1
        total += 1
    best = max(range(len(moves)), key=lambda k: (wins[k] / tries[k], tries[k]))
    rate = wins[best] / tries[best]
    return Choice(moves[best], rate, total, f"这样做赢面大约 {round(rate * 100)}%")
