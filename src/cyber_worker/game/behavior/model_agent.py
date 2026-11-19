"""通用的「有前向模型就能玩」的分层智能体：护盾先排除活不下去的动作，仲裁在两个技能之间选，技能在剩下的动作里挑。
不认识任何具体游戏：只用前向模型（planning/forward.py；各大类模板都是）、WorldState 里东西的角色（good / bad）和看到的得分。

技能：
  advance  推进：短程搜索 + 末端价值挑最好的；一样好时不动。末端价值默认是共用价值函数（genre/value.py）作用在
           模板的局面度量上（离输远近、余地、离目标多近），得分按「平时一次得分」归一到同一尺度；
           这一类有学过的价值网络（和得分同单位）时用它
  collect  拿奖励：画面上有 good 的东西时，挑短程内得分最多的；短程内拿不到就不出手
仲裁：collect 挑的动作按 advance 的评估，比 advance 自己的选择差出「平时一次得分 × RISK_SHARE」以上就不采纳
（不为一次得分把自己放进明显更险的局面）。「平时一次得分」由这局看到的得分变化统计，不写死任何游戏的分值。
"""
from __future__ import annotations

import math
from collections.abc import Callable

from ..genre.value import DEFAULT, REWARD_CLIP, value
from ..planning.forward import ForwardModel, pick, returns
from ..planning.shield import SurvivalShield
from ..state import WorldState

RISK_SHARE = 0.5      # 为拿一次奖励最多接受的价值损失：平时一次得分的这么多倍
SCALE_DECAY = 0.9     # 平时一次得分（指数滑动平均）


class Advance:
    name = "advance"

    def __init__(self, depth: int = 6):
        self.depth = depth

    def scores(self, model: ForwardModel, s, leaf, reward) -> dict:
        return returns(model, s, self.depth, leaf, reward=reward)


class Collect:
    name = "collect"

    def __init__(self, depth: int = 9):
        self.depth = depth

    def applicable(self, state: WorldState) -> bool:
        return bool(state.of_role("good"))

    def act(self, model: ForwardModel, s, allowed: list):
        sc = returns(model, s, self.depth)
        if max(sc.get(a, -math.inf) for a in allowed) <= 0:
            return None                                   # 短程内拿不到（或拿到前会终止）：交回 advance
        return pick(sc, allowed, getattr(model, "idle", None))


class ModelAgent:
    """act(state) → 前向模型的动作（state.model 是这个前向模型的局面）。
    value：学过的价值网络（和得分同单位）；None = 用共用价值函数作用在 model.measure 上（模板都有 measure）。"""

    def __init__(self, model: ForwardModel, value: Callable | None = None, shield=None,
                 depth: int = 6, collect_depth: int = 9, horizon: int = 9, weights=None):
        """weights：共用价值函数的权重（这个游戏练出来的）；None = 模板这一类的默认。"""
        self.model, self.learned = model, value
        self.weights = weights or getattr(model, "weights", None) or DEFAULT
        self.shield = shield or SurvivalShield(model, horizon)
        self.options = {"advance": Advance(depth), "collect": Collect(collect_depth)}
        self.goal = "advance"
        self.scale = 1.0                                   # 平时一次得分
        self._score: float | None = None

    def _track(self, state: WorldState) -> None:
        score = float(state.hud.get("score", 0) or 0)
        if self._score is not None and score > self._score:
            self.scale = SCALE_DECAY * self.scale + (1 - SCALE_DECAY) * (score - self._score)
        self._score = score

    def _units(self):
        """(末端价值, 得分换算, 一次得分在这个尺度下值多少)。"""
        if self.learned is not None:
            return self.learned, None, self.scale
        w, scale = self.weights, max(self.scale, 1e-6)

        def leaf(s):
            return value(self.model.measure(s, 0.0, False), w, scale)

        def reward(r):
            return w.reward * max(-REWARD_CLIP, min(REWARD_CLIP, r / scale))
        return leaf, reward, w.reward

    def act(self, state: WorldState):
        self._track(state)
        s, m = state.model, self.model
        allowed = self.shield.allowed(state, list(m.actions(s)))
        if len(allowed) == 1:
            return allowed[0]
        leaf, reward, one = self._units()
        sc = self.options["advance"].scores(m, s, leaf, reward)
        idle = getattr(m, "idle", None)
        a, self.goal = pick(sc, allowed, idle), "advance"
        if self.options["collect"].applicable(state):
            c = self.options["collect"].act(m, s, allowed)
            if c is not None and sc.get(c, -math.inf) >= sc.get(a, -math.inf) - RISK_SHARE * one:
                a, self.goal = c, "collect"
        return a
