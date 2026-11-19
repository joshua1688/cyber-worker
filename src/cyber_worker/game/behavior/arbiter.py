"""目标仲裁（goal arbitration）：全局只有一个地方决定当前目标 Goal = 选项 + 对象。
目标完成 / 失败 / 被高层规划器替换时才切换；停滞且局面静止时升级为 commit（停滞处理）。
HierarchicalAgent = 仲裁 → 选项给出动作 → 护盾校验，不通过时在护盾允许的动作里按价值兜底。"""
from __future__ import annotations

from dataclasses import dataclass

from ..envs.actions import Action
from ..planning.shield import GridShield, Shield
from ..state import Thing, WorldState
from .options import Collect, Explore, Status, Survive

STALL_COMMIT = 150      # 停滞阈值（步）：无回报且目标集合不变超过此步数，收集升级为 commit


@dataclass
class Goal:
    option: str
    target: Thing | None = None
    source: str = "arbiter"          # arbiter / planner（高层规划器）


class Arbiter:
    def __init__(self):
        self.goal: Goal | None = None
        self.visits: dict = {}               # 本回合各位置的访问计数（安全探索用）
        self.options = {"collect": Collect(), "commit": Collect(commit=True),
                        "explore": Explore(self.visits),
                        "survive": Survive()}
        self.t = self.gain_at = self.static_since = 0
        self.goal_cells: set = set()
        self.score = 0.0
        self.proposed: Goal | None = None

    def propose(self, goal: Goal) -> None:
        """高层规划器下发目标（下一次 update 时生效，替换当前目标）。"""
        self.proposed = goal

    def _track(self, state: WorldState) -> None:
        pos = tuple(int(v) for v in state.me.position)
        self.visits[pos] = self.visits.get(pos, 0) + 1
        score = float(state.hud.get("score", 0) or 0)
        if score > self.score:
            self.gain_at = self.t
        self.score = score
        cells = {t.box for t in state.of_role("good")}
        if cells != self.goal_cells:
            self.goal_cells, self.static_since = cells, self.t

    def _nearest_good(self, state: WorldState) -> list[Thing]:
        hx, hy = state.me.position
        return sorted(state.of_role("good"), key=lambda t: abs(t.box[0] - hx) + abs(t.box[1] - hy))

    def update(self, state: WorldState) -> Goal:
        self._track(state)
        self.t += 1
        if self.proposed is not None:
            self.goal, self.proposed = self.proposed, None
        g = self.goal
        if g is not None and g.option not in ("survive", "explore"):
            st = self.options[g.option].status(state, g.target)
            if st is not Status.RUNNING or not self.options[g.option].applicable(state, g.target):
                g = None
        stalled = self.t - self.gain_at >= STALL_COMMIT and self.t - self.static_since >= STALL_COMMIT
        if g is None or g.option in ("survive", "explore") or (stalled and g.option == "collect"):
            # 探索的价值来自信息增益：部分可观测（有未探索区域）或没有已知目标时探索；
            # 完全可观测且目标可见但暂不可达时保命，等待路径释放
            explore = (state.partial or not state.of_role("good")) and self.options["explore"].applicable(state, None)
            g = Goal("explore") if explore else Goal("survive")
            for kind in (("collect", "commit") if stalled else ("collect",)):
                pick = next((t for t in self._nearest_good(state) if self.options[kind].applicable(state, t)), None)
                if pick is not None:
                    g = Goal(kind, pick)
                    break
        self.goal = g
        return g


class HierarchicalAgent:
    """分层智能体（网格版骨架）：仲裁 → 选项 → 护盾。fallback：护盾允许集合上的打分器（默认 agent.decide_shared）。"""

    def __init__(self, shield: Shield | None = None, fallback=None, planner=None):
        """planner：高层规划器 planner(state, facts) → Goal | None；None = 不升级（纯程序）。"""
        from .escalation import Escalation
        self.arbiter, self.shield, self.fallback = Arbiter(), shield or GridShield(), fallback
        self.escalation = Escalation(self.arbiter, planner) if planner else None

    def act(self, state: WorldState, late: bool = False) -> Action:
        """late：本帧画面已滞后，按键可能晚一格生效（延迟补偿，latency compensation）。"""
        from .. import agent
        if self.escalation:
            self.escalation.tick(state)
        goal = self.arbiter.update(state)
        w = state.model
        candidates = [Action("move", d) for d in ("up", "down", "left", "right")
                      if not (w.snake and d == {"up": "down", "down": "up", "left": "right", "right": "left"}[w.heading])]
        allowed = self.shield.allowed(state, candidates, strict=goal.option != "commit", late=late)
        proposal = self.arbiter.options[goal.option].act(state, goal.target)
        if proposal is not None and proposal in allowed:
            return proposal
        pick = (self.fallback or (lambda s: agent.decide_shared(s.model.copy(), s.model.heading, s.model.heading, late)))(state)
        a = Action("move", pick)
        return a if a in allowed or not allowed else allowed[0]
