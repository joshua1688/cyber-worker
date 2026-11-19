"""停滞检测与升级（stall detection + escalation）：程序无法解释的停滞交给高层规划器（大模型），异步调用，不阻塞控制循环。

程序可解释的停滞（局面静止 → commit）由仲裁者自己处理，不升级；其余情况（打转、长时间无回报且局面在变）升级。
规划器是可注入的可调用对象：planner(state, facts) → Goal | None。等待回复期间仲裁者照常给出目标，回复到达后经
Arbiter.propose 生效。同一类处理重复多次仍无进展时停止升级并上报（escalation_reason 同义）。
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor

from ..state import WorldState
from .arbiter import Arbiter, Goal

STALL_STEPS = 100        # 无回报步数阈值
LOOP_WINDOW, LOOP_CELLS = 60, 20   # 最近 LOOP_WINDOW 步只到过不超过 LOOP_CELLS 个位置：打转
COOLDOWN = 120           # 两次升级之间的最少步数
GIVE_UP = 3              # 同一种处理连续这么多次无进展：停止升级，上报用户


class Escalation:
    def __init__(self, arbiter: Arbiter, planner, pool: ThreadPoolExecutor | None = None):
        self.arbiter, self.planner = arbiter, planner
        self.pool = pool or ThreadPoolExecutor(1)
        self.job: Future | None = None
        self.trail: list = []
        self.asked_at = -COOLDOWN
        self.tried: list[str] = []
        self.report: str | None = None

    def facts(self, state: WorldState) -> dict:
        a = self.arbiter
        return {"steps_without_reward": a.t - a.gain_at, "positions": len(set(self.trail)),
                "goal": a.goal.option if a.goal else None, "tried": list(self.tried)}

    def tick(self, state: WorldState) -> None:
        a = self.arbiter
        if a.t == a.gain_at:
            self.tried.clear()
        self.trail = (self.trail + [state.me.position])[-LOOP_WINDOW:]
        if self.job is not None and self.job.done():
            goal, self.job = self._result(), None
            if goal is not None:
                self.tried.append(goal.option)
                if self.tried.count(goal.option) >= GIVE_UP:
                    self.report = f"同一种处理（{goal.option}）试了 {GIVE_UP} 次仍无进展"
                else:
                    a.propose(goal)
        dry = a.t - a.gain_at
        looping = len(self.trail) >= LOOP_WINDOW and len(set(self.trail)) <= LOOP_CELLS
        explained = a.t - a.static_since >= dry          # 停滞期间局面一直静止：仲裁者的 commit 负责
        if (self.job is None and self.report is None and (dry >= STALL_STEPS or looping) and not explained
                and a.t - self.asked_at >= COOLDOWN):
            self.asked_at = a.t
            self.job = self.pool.submit(self.planner, state, self.facts(state))

    def _result(self) -> Goal | None:
        try:
            g = self.job.result()
        except Exception:
            return None
        return g if isinstance(g, Goal) else None

    @property
    def waiting(self) -> bool:
        return self.job is not None
