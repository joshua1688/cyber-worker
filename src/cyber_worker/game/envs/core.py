"""环境接口（Gymnasium 约定）：reset(seed) → (obs, info)；step(action) → (obs, reward, terminated, truncated, info)。

同一个智能体既能跑模拟器（GridEnv）也能跑真窗口（WindowEnv）：观测统一为 WorldState（窗口环境在感知接入前为原始帧），
动作统一为语义动作 Action（actions.py）。
"""
from __future__ import annotations

import random
from typing import Any, Protocol

from .. import grid_sim
from ..state import WorldState, from_grid, from_runner
from .actions import Action, ActionMap


class Env(Protocol):
    action_names: tuple[str, ...]          # 本环境支持的语义动作（动作空间）

    def reset(self, seed: int | None = None) -> tuple[Any, dict]: ...

    def step(self, action: Action) -> tuple[Any, float, bool, bool, dict]: ...

    def close(self) -> None: ...


class GridEnv:
    """网格模拟器环境：包装 grid_sim。make：rng → World 的关卡生成器；max_steps：截断步数。"""
    action_names = ("move",)

    def __init__(self, make, max_steps: int = 1000):
        self.make, self.max_steps = make, max_steps
        self.world: grid_sim.World | None = None
        self.t = 0

    def reset(self, seed: int | None = None) -> tuple[WorldState, dict]:
        self.world, self.t = self.make(random.Random(seed)), 0
        return from_grid(self.world, 0), {}

    def step(self, action: Action) -> tuple[WorldState, float, bool, bool, dict]:
        if action.name != "move":
            raise ValueError(f"GridEnv supports move only, got {action.name}")
        before = self.world.score
        grid_sim.step(self.world, str(action.value), "none")
        self.t += 1
        reward = float(self.world.score - before)
        return from_grid(self.world, self.t), reward, bool(self.world.dead), self.t >= self.max_steps, {}

    def close(self) -> None:
        self.world = None


class RunnerEnv:
    """横版跑酷模拟器环境：包装 runner_sim。动作：jump / crouch，None = 不动。mode：关卡（dino / cave / random）。"""
    action_names = ("jump", "crouch")

    def __init__(self, mode: str = "random", max_steps: int = 300):
        self.mode, self.max_steps = mode, max_steps
        self.side = None
        self.t = 0

    def reset(self, seed: int | None = None) -> tuple[WorldState, dict]:
        from .. import runner_sim
        self.side, self.t = runner_sim.make(self.mode, random.Random(seed)), 0
        return from_runner(self.side, 0), {}

    def step(self, action: Action | None) -> tuple[WorldState, float, bool, bool, dict]:
        from .. import runner_sim
        if action is not None and action.name not in self.action_names:
            raise ValueError(f"RunnerEnv supports jump / crouch, got {action.name}")
        before = self.side.score
        runner_sim.step(self.side, action.name if action is not None else "none")
        self.t += 1
        return (from_runner(self.side, self.t), float(self.side.score - before), bool(self.side.dead),
                self.t >= self.max_steps, {})

    def close(self) -> None:
        self.side = None


class WindowEnv:
    """真实游戏窗口环境：观测 = 游戏区域帧；动作经 ActionMap 编译为输入事件，按时间顺序发给窗口。
    奖励 / 结束由 HUD 解析器提供（hud：frame → dict，含 score / over）；感知管线接入前观测为原始帧。"""

    def __init__(self, window, action_map: ActionMap, frames, hud=None, clock=None):
        import time
        self.win, self.map, self.frames, self.hud = window, action_map, frames, hud
        self.clock = clock or time
        self.score = 0.0
        self.action_names = tuple(sorted({s.split(".")[0] for s in action_map.bindings}))

    def _observe(self):
        frame = self.frames()
        info = self.hud(frame) if self.hud else {}
        return frame, info

    def reset(self, seed: int | None = None):
        if self.map.supports("restart"):
            self.send(Action("restart"))
        frame, info = self._observe()
        self.score = float(info.get("score", 0) or 0)
        return frame, info

    def send(self, action: Action) -> None:
        start = self.clock.monotonic()
        for ev in sorted(self.map.compile(action), key=lambda e: e.at):
            wait = start + ev.at - self.clock.monotonic()
            if wait > 0:
                self.clock.sleep(wait)
            if ev.device == "key":
                (self.win.key_down if ev.op == "down" else self.win.key_up)(ev.code)
            elif hasattr(self.win, "mouse"):
                self.win.mouse(ev.op, ev.code)

    def step(self, action: Action):
        self.send(action)
        frame, info = self._observe()
        score = float(info.get("score", self.score) or 0)
        reward, self.score = score - self.score, score
        return frame, reward, bool(info.get("over")), False, info

    def close(self) -> None:
        pass
