"""以物体为中心的世界状态（object-centric state）与自我识别（self-identification / contingency awareness）。

上层（规划、技能、高层规划器）只读 WorldState，不关心它来自哪种感知（颜色分块、SAM、检测器）或模拟器。
自我识别按可控性：动作施加后，位移与动作方向一致的跟踪对象是智能体自身；不依赖颜色或外观。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from . import grid_sim


class Space(StrEnum):
    GRID = "grid"            # 离散网格（贪吃蛇、迷宫、推箱子）
    LANE = "lane"            # 一维（跑酷）
    PLANE = "plane"          # 连续二维平面（俯视、横版）
    WORLD3D = "world3d"      # 三维


@dataclass
class Thing:
    """一个被跟踪的对象。kind：奖励 / 障碍 / 危险 / 敌人 / 没用的（engine.things.KINDS）；
    role：good / bad / none（规划用）；by：标注来源 user > seen > model（来源优先级）。"""
    id: int
    sig: str
    kind: str | None
    role: str
    box: tuple[float, float, float, float]
    velocity: tuple[float, float] = (0.0, 0.0)
    by: str = "model"

    @property
    def center(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.box
        return (x0 + x1) / 2, (y0 + y1) / 2


@dataclass
class Agent:
    """智能体自身：一组跟踪编号（头部在前，其后是身体 / 附属物）。"""
    ids: list[int]
    position: tuple[float, float]
    heading: str | None = None
    hp: float | None = None


@dataclass
class WorldState:
    space: Space
    me: Agent | None
    things: list[Thing] = field(default_factory=list)
    hud: dict = field(default_factory=dict)            # 分数、血量、时间（HUD 解析结果）
    t: float = 0.0
    partial: bool = False                             # 部分可观测（partial observability）：地图随移动展开，有未探索区域
    model: object = None                              # 该空间的前向模型状态（网格时为 grid_sim.World），供规划使用

    def of_role(self, role: str) -> list[Thing]:
        return [x for x in self.things if x.role == role]


def from_grid(w: grid_sim.World, t: float = 0.0) -> WorldState:
    """模拟器网格 → WorldState（格子坐标即 box）。自身 = 蛇头 + 身体，不进入 things。"""
    def cell(i, c, sig, kind, role):
        return Thing(i, sig, kind, role, (c[0], c[1], c[0] + 1, c[1] + 1), by="seen")
    things, i = [], 0
    for c in w.goals:
        things.append(cell(i, c, "goal", "奖励", "good"))
        i += 1
    for c in sorted(w.walls):
        things.append(cell(i, c, "wall", "障碍", "bad"))
        i += 1
    for c in sorted(w.pits):
        things.append(cell(i, c, "pit", "危险", "bad"))
        i += 1
    for e in w.enemies:
        things.append(Thing(i, f"enemy:{e.kind}", "敌人", "bad", (e.x, e.y, e.x + 1, e.y + 1), (e.dx, e.dy), "seen"))
        i += 1
    me = Agent(ids=list(range(-1, -1 - len(w.body), -1)), position=w.head, heading=w.heading, hp=w.hp or None)
    return WorldState(Space.GRID, me, things, {"score": w.score}, t, model=w)


def from_runner(s, t: float = 0.0) -> WorldState:
    """横版跑酷模拟器（runner_sim.Side）→ WorldState（一维车道：x = 离自己几格，y = 高度格）。"""
    things = []
    for i, o in enumerate(s.things):
        if o.kind == "coin":
            things.append(Thing(i, "coin", "奖励", "good", (o.x, o.h, o.x + 1, o.h + 1), by="seen"))
        elif o.kind == "gap":
            things.append(Thing(i, "gap", "危险", "bad", (o.x, -1, o.x + o.h, 0), by="seen"))
        else:
            y = o.h if o.kind in ("bar", "bird") else 0
            top = y + (2 if o.kind == "tall" else 1)
            v = (-(s.speed + (o.vx if o.kind == "bird" else 0)), 0.0)
            things.append(Thing(i, o.kind, "障碍", "bad", (o.x, y, o.x + 1, top), v, "seen"))
    me = Agent(ids=[-1], position=(0, s.height), heading="right")
    return WorldState(Space.LANE, me, things, {"score": s.score}, t, model=s)


def from_falling(st, score: float = 0.0, t: float = 0.0) -> WorldState:
    """下落摆放（genre/templates/falling.State）→ WorldState：堆起来的格子是障碍；没有「自己」的位置（操作的是落下的那块）。"""
    things = [Thing(i, f"cell:{int(st.board[y, x])}", "障碍", "bad", (x, y, x + 1, y + 1), by="seen")
              for i, (y, x) in enumerate(zip(*st.board.nonzero(), strict=True))]
    return WorldState(Space.GRID, None, things, {"score": score}, t, model=st)


def identify_self(before: dict[int, tuple[float, float]], after: dict[int, tuple[float, float]],
                  direction: tuple[int, int], min_move: float = 0.5, max_side: float = 0.25) -> list[int]:
    """可控性检测（contingency）：施加方向动作后，沿该方向移动（侧向偏移小）的跟踪对象。
    before / after：跟踪编号 → 中心位置（同一尺度，如格子或像素 / 格长）。多个时按沿方向位移降序。"""
    dx, dy = direction
    hits = []
    for k, (x0, y0) in before.items():
        if k not in after:
            continue
        x1, y1 = after[k]
        along = (x1 - x0) * dx + (y1 - y0) * dy
        side = abs((x1 - x0) * dy) + abs((y1 - y0) * dx)
        if along >= min_move and side <= max_side * max(along, 1e-9):
            hits.append((along, k))
    return [k for _, k in sorted(hits, reverse=True)]


def attached_to(head: int, positions: dict[int, tuple[float, float]], reach: float = 1.01) -> list[int]:
    """与自身头部相连的对象链（身体、拖尾）：从头部出发，按相邻（距离 ≤ reach）做连通扩展。
    调用方只传入「与头部同步运动」的对象，避免把相邻的静物并入。"""
    if head not in positions:
        return []
    chain, frontier = [head], [head]
    left = {k: p for k, p in positions.items() if k != head}
    while frontier:
        cx, cy = positions[frontier.pop()]
        near = [k for k, (x, y) in left.items() if abs(x - cx) + abs(y - cy) <= reach]
        for k in near:
            chain.append(k)
            frontier.append(k)
            left.pop(k)
    return chain
