"""选项框架（options framework）：带参数的子策略，有启动条件、内部策略、终止条件。只读 WorldState，只输出语义动作。"""
from __future__ import annotations

from enum import StrEnum
from typing import Protocol

from ..envs.actions import Action
from ..state import Thing, WorldState


class Status(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Option(Protocol):
    name: str

    def applicable(self, state: WorldState, target: Thing | None) -> bool: ...

    def act(self, state: WorldState, target: Thing | None) -> Action | None: ...

    def status(self, state: WorldState, target: Thing | None) -> Status: ...


def _cell(t: Thing) -> tuple[int, int]:
    return int(t.box[0]), int(t.box[1])


class Collect:
    """网格上的收集：沿最短路径（静态或时间扩展）前往目标格。
    commit=False 时要求到达后仍有逃生路径（escape route）；commit=True 时放宽为拿到回报后不立即困死（agent.commit_route）。"""
    name = "collect"

    def __init__(self, commit: bool = False):
        self.commit = commit

    def _route(self, state: WorldState, target: Thing):
        from .. import agent
        w = state.model.copy()
        w.goals = [_cell(target)]
        if not self.commit:
            first = agent.plan_to_goal(w)
            return [first] if first else None
        return agent.commit_route(w)

    def applicable(self, state, target):
        return target is not None and self._route(state, target) is not None

    def act(self, state, target):
        route = self._route(state, target) if target is not None else None
        return Action("move", route[0]) if route else None

    def status(self, state, target):
        if target is None or all(t.id != target.id or _cell(t) != _cell(target) for t in state.things):
            return Status.SUCCEEDED if state.hud.get("score", 0) else Status.FAILED
        return Status.RUNNING


class Survive:
    """保持逃生路径（等待时机）：选执行后能追到尾部、离尾部最远、剩余空间最大的方向。"""
    name = "survive"

    def applicable(self, state, target):
        return True

    def act(self, state, target):
        from .. import agent
        w = state.model
        return Action("move", agent.keep_escape_route(w, w.heading))

    def status(self, state, target):
        return Status.RUNNING


class Explore:
    """安全探索（safe exploration）：在护盾和逃生路径约束内，按访问计数（count-based exploration）前往最近的
    访问次数最少的格子（frontier）；没有满足约束的方向时返回 None，由仲裁者退回 Survive。
    访问计数由仲裁者每步记录（visits），按回合清零。"""
    name = "explore"

    def __init__(self, visits: dict):
        self.visits = visits

    def _safe_moves(self, w):
        from .. import agent, grid_sim
        back = {"up": "down", "down": "up", "left": "right", "right": "left"}
        out = []
        for d in ("up", "down", "left", "right"):
            if w.snake and d == back.get(w.heading):
                continue
            x = w.copy()
            x.respawn_goals = False
            grid_sim.step(x, d, "none")
            if not x.dead and agent.has_escape_route(x):
                out.append((d, x))
        return out

    def _frontier_distance(self, x) -> tuple[int, int]:
        """从执行后的头部出发 BFS：(最近的最少访问格的访问次数, 距离)。越小越好。"""
        from collections import deque
        start = x.head
        seen, q = {start: 0}, deque([start])
        best = (self.visits.get(start, 0), 0)
        while q and len(seen) < 400:
            c = q.popleft()
            key = (self.visits.get(c, 0), seen[c])
            if key < best:
                best = key
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                n = (c[0] + dx, c[1] + dy)
                if n not in seen and x.free(*n):
                    seen[n] = seen[c] + 1
                    q.append(n)
        return best

    def applicable(self, state, target):
        return bool(self._safe_moves(state.model))

    def act(self, state, target):
        from .. import grid_sim
        moves = self._safe_moves(state.model)
        if not moves:
            return None
        d, _ = min(moves, key=lambda m: (self._frontier_distance(m[1]), -grid_sim.room(m[1], m[1].head, cap=300)))
        return Action("move", d)

    def status(self, state, target):
        return Status.RUNNING
