"""安全护盾（shielding）：在策略选择之前，用前向模型把会导致终止或自困的动作作为硬约束排除。
护盾只做排除，不做选择；被排除的动作不进入价值比较。"""
from __future__ import annotations

from typing import Protocol

from .. import grid_sim
from ..envs.actions import Action
from ..state import WorldState


class Shield(Protocol):
    def allowed(self, state: WorldState, candidates: list[Action], strict: bool = True, late: bool = False) -> list[Action]: ...


class GridShield:
    """网格护盾：一步终止（撞墙、撞自身、陷阱、敌人）排除；蛇类且身长 > trap_len 时，执行后头部到不了尾部且剩余空间
    不足身长（自困）也排除。全部被排除时退回「不立即终止」的集合，再为空则原样返回（交给上层处理）。"""

    def __init__(self, trap_len: int = 3):
        self.trap_len = trap_len

    def _dies(self, w: grid_sim.World, a: Action) -> bool:
        x = w.copy()
        x.respawn_goals = False
        grid_sim.step(x, str(a.value), "none")
        return bool(x.dead)

    def _dies_late(self, w: grid_sim.World, a: Action) -> bool:
        """按键晚一格生效：先沿当前朝向走一格再执行。"""
        if not w.snake or a.value == w.heading:
            return False
        x = w.copy()
        x.respawn_goals = False
        grid_sim.step(x, w.heading, "none")
        if x.dead:
            return False                      # 直行本身就会终止：不以延迟为由排除转向
        grid_sim.step(x, str(a.value), "none")
        return bool(x.dead)

    def allowed(self, state: WorldState, candidates: list[Action], strict: bool = True, late: bool = False) -> list[Action]:
        """strict=False：只排除立即终止（上层已接受自困风险，如 commit）。late：额外排除延迟一格生效会终止的转向。"""
        from .. import lookahead
        w = state.model
        alive = [a for a in candidates if not self._dies(w, a)]
        if not alive:
            return list(candidates)
        if late:
            alive = [a for a in alive if not self._dies_late(w, a)] or alive
        if not strict or not (w.snake and len(w.body) > self.trap_len):
            return alive
        free = [a for a in alive if not lookahead.trapped(w, str(a.value))]
        return free or alive



class SurvivalShield:
    """通用护盾（任何有前向模型的游戏）：动作执行后，只要还存在一串后续动作能在 horizon 步内都不终止就允许；
    否则排除。全部被排除时原样返回（躲不过，交给上层挑代价最小的）。"""

    def __init__(self, model, horizon: int = 9):
        self.model, self.horizon = model, horizon

    def allowed(self, state: WorldState, candidates: list, strict: bool = True, late: bool = False) -> list:
        from .forward import survives
        ok = []
        for a in candidates:
            n, _, dead = self.model.step(state.model, a)
            if not dead and survives(self.model, n, self.horizon - 1):
                ok.append(a)
        return ok or list(candidates)
