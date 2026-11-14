"""Grid-world simulator for training and evaluating low-level policies.

One generic world: walls, goals, enemies (chase / patrol / fall / lane), and a player that is one cell
or a growing snake. Every game is a set of rules on this world, so the same converter turns any of them
into the same text, and the same teacher scores the moves.
"""
from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, field

DIRS4 = ["up", "down", "left", "right"]
DIAG = ["up_left", "up_right", "down_left", "down_right"]
DIRS8 = DIRS4 + DIAG
MOVES = DIRS8 + ["stay"]           # 第一题：往哪走（8 个方向 + 不动）
FIRES = ["none"] + DIRS8           # 第二题：往哪打（不开火 + 8 个方向）
ACTIONS = DIRS4 + ["stay"]         # 旧名字：只能走 4 个方向的游戏
DELTA = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0), "stay": (0, 0),
         "up_left": (-1, -1), "up_right": (1, -1), "down_left": (-1, 1), "down_right": (1, 1)}
FIRE_CD, SHOT_SPEED = 3, 2


@dataclass
class Enemy:
    x: int
    y: int
    kind: str            # chase / patrol / fall / lane / turret / bullet / beam / bomb / ball / fruit
    dx: int = 0
    dy: int = 0
    timer: int = 0       # 激光、炸弹：还有几帧预警（>0）/ 爆发（<=0）；炮台：几帧开一枪
    cells: tuple = ()    # 激光、炸弹覆盖的格子

    @property
    def armed(self):
        return self.kind in ("beam", "bomb") and self.timer <= 0


DEADLY = {"chase", "patrol", "fall", "lane", "turret", "bullet", "invader", "wave", "arc", "homing", "emitter", "path"}
WAVE = [0, 1, 1, 0, -1, -1]          # 波浪弹：边往下走边左右摆
SHOOTABLE = {"chase", "patrol", "turret", "invader"}
CATCH = {"ball", "fruit"}


def spike_up(world, c, tick=None):
    period, phase, on = world.spikes[c]
    return ((world.tick if tick is None else tick) + phase) % period < on


def hurt(world, src):
    """碰到危险：没有血条就没命；有血条按这种东西的伤害扣血，扣光才没命。"""
    if world.invuln > 0:
        return
    if not world.hp:
        world.dead = True
        return
    h = world.harm.get(src, (1, 1))
    if h == "kill":
        world.dead = True
        return
    world.hp -= world.rng.randint(*h)
    world.invuln = 2
    if world.hp <= 0:
        world.dead = True


def hit_by(world):
    """是什么撞上了我（没有就 None）。"""
    body = set(world.body)
    for c in world.spikes:
        if c in body and spike_up(world, c):
            return "spike"
    for e in world.enemies:
        if e.kind in DEADLY and (e.x, e.y) in body:
            return e.kind
        if e.armed and body & set(e.cells):
            return e.kind
    return None


def deadly_cells(world):
    out = {c for c in world.spikes if spike_up(world, c)}
    for e in world.enemies:
        if e.kind in DEADLY:
            out.add((e.x, e.y))
        elif e.armed:
            out |= set(e.cells)
    return out


def warned_cells(world):
    """预警中（还没爆）的激光、炸弹范围。"""
    out = {c for c in world.spikes if not spike_up(world, c) and spike_up(world, c, world.tick + 2)}
    for e in world.enemies:
        if e.kind in ("beam", "bomb") and e.timer > 0:
            out |= set(e.cells)
    return out


@dataclass
class World:
    w: int
    h: int
    walls: set
    body: list           # player cells, head first; length 1 unless snake
    goals: list
    enemies: list
    snake: bool = False
    heading: str = "right"
    grow: int = 0
    goal_kind: str = "fruit"
    respawn_goals: bool = True
    exit_goal: bool = False   # 过马路：到对面就赢
    row_lock: int = -1        # 接球、接水果：只能在这一排左右走
    catch_mode: bool = False  # 目标是会动的东西的落点（每帧重算）
    can_fire: bool = False    # 这个游戏能开火
    cooldown: int = 0         # 还要几帧才能再开火
    fire_dirs: tuple = ("up", "down", "left", "right")
    diagonal: bool = False    # 能不能斜着走
    spawn_every: int = 0      # 竞技场：每隔几帧从边上冒一个追兵
    pits: set = field(default_factory=set)      # 坑洞：踩进去就死
    spikes: dict = field(default_factory=dict)  # 定时陷阱：格子 -> (周期, 相位, 冒出来几帧)
    tick: int = 0
    score: int = 0
    dead: bool = False
    won: bool = False
    rng: random.Random = field(default_factory=random.Random)
    goal_life: int = 0                                  # 打地鼠：目标冒出来几帧后就缩回去（0 = 一直在）
    goal_age: dict = field(default_factory=dict)
    goal_move: float = 0.0                              # 奖励会自己跑：每帧有这么大概率挪一格
    hp: int = 0                                         # 血：0 = 没有血条（碰到危险就没命）
    harm: dict = field(default_factory=dict)            # 每种危险掉多少血：(最少, 最多) 或 "kill"
    goal_val: tuple = (1, 1)                            # 吃到一个奖励加多少分：(最少, 最多)
    wall_block: bool = False                            # 墙是挡路（走不进去）还是撞上就没命
    invuln: int = 0                                     # 刚挨过打，无敌几帧

    @property
    def head(self):
        return self.body[0]

    def free(self, x, y):
        """能不能走进这一格：不出界、不是墙、不是自己的身体（蛇尾这一步会挪走，可以跟上去）。"""
        if not (0 <= x < self.w and 0 <= y < self.h) or (x, y) in self.walls or (x, y) in self.pits:
            return False
        if self.row_lock >= 0 and y != self.row_lock:
            return False
        return (x, y) not in (self.body[:-1] if self.snake else [])

    def copy(self):
        c = World(self.w, self.h, self.walls, list(self.body), list(self.goals),
                  [Enemy(e.x, e.y, e.kind, e.dx, e.dy, e.timer, e.cells) for e in self.enemies], self.snake,
                  self.heading, 0, self.goal_kind, self.respawn_goals, self.exit_goal, self.row_lock,
                  self.catch_mode, self.can_fire, self.cooldown, self.fire_dirs, self.diagonal, self.spawn_every,
                  self.pits, self.spikes, self.tick, self.score, self.dead, self.won, random.Random(self.rng.random()))
        c.goal_life, c.goal_age, c.goal_move = self.goal_life, dict(self.goal_age), self.goal_move
        c.hp, c.harm, c.goal_val, c.wall_block, c.invuln = self.hp, self.harm, self.goal_val, self.wall_block, self.invuln
        return c

    def empty_cells(self):
        taken = set(self.body) | set(self.goals) | {(e.x, e.y) for e in self.enemies} | self.pits | set(self.spikes)
        return [(x, y) for x in range(self.w) for y in range(self.h) if (x, y) not in self.walls and (x, y) not in taken]


OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}


def moves(world) -> list:
    """这个游戏能往哪走。"""
    return DIRS4 + (DIAG if world.diagonal and not world.snake else []) + ["stay"]


def fires(world) -> list:
    """这个游戏能往哪打。"""
    return ["none"] + (list(world.fire_dirs) if world.can_fire else [])


def actions(world) -> list:
    return moves(world)


def fly_shots(world):
    """我的子弹：一帧飞 SHOT_SPEED 格，打中能打的敌人就一起消失。"""
    gone = []
    for e in world.enemies:
        if e.kind != "shot":
            continue
        for _ in range(SHOT_SPEED):
            e.x, e.y = e.x + e.dx, e.y + e.dy
            if not (0 <= e.x < world.w and 0 <= e.y < world.h) or (e.x, e.y) in world.walls:
                gone.append(e)
                break
            hit = [o for o in world.enemies if o.kind in SHOOTABLE and (o.x, o.y) == (e.x, e.y) and o not in gone]
            if hit:
                gone += [e, hit[0]]
                world.score += 1
                break
    for e in gone:
        if e in world.enemies:
            world.enemies.remove(e)


def step(world: World, action: str, fire: str = "none") -> World:
    """One tick, in place: player fires and moves (both in the same tick), eats, enemies move, collisions."""
    if world.dead or world.won:
        return world
    if world.cooldown:
        world.cooldown -= 1
    if action.startswith("fire_"):   # 旧写法：开火、人不动
        fire, action = action[5:], "stay"
    if fire != "none" and world.can_fire and world.cooldown == 0 and fire in world.fire_dirs:
        dx, dy = DELTA[fire]
        world.enemies.append(Enemy(world.head[0], world.head[1], "shot", dx, dy))
        world.cooldown = FIRE_CD
    if action in DIAG and not (world.diagonal and not world.snake):
        action = "stay" if not world.snake else world.heading   # 这个游戏不能斜着走
    fly_shots(world)
    if world.snake:
        if action == "stay" or (action == OPPOSITE.get(world.heading) and len(world.body) > 1):
            action = world.heading      # 蛇不能停，也不能掉头：不动 = 接着往前
        world.heading = action
    if action != "stay":
        dx, dy = DELTA[action]
        nx, ny = world.head[0] + dx, world.head[1] + dy
        if not world.free(nx, ny):
            inside = 0 <= nx < world.w and 0 <= ny < world.h
            if world.wall_block and not world.snake and (not inside or (nx, ny) in world.walls):
                nx, ny = world.head      # 墙挡路：走不进去，原地不动
            elif inside and (nx, ny) in world.pits:
                hurt(world, "pit")
                if world.dead:
                    return world
                nx, ny = world.head      # 坑没要命：掉一点血，退回原地
            else:
                world.dead = True           # 撞墙、撞自己
                return world
        ate = (nx, ny) in world.goals
        world.body.insert(0, (nx, ny))
        if not world.snake:
            world.body = world.body[:1]
        elif not ate:
            world.body.pop()            # 没吃到：尾巴跟上来；吃到了：长一格
    if world.head in world.goals:
        world.goals.remove(world.head)
        world.score += world.rng.randint(*world.goal_val)
        if world.respawn_goals:
            cells = world.empty_cells()
            if cells:
                world.goals.append(world.rng.choice(cells))
    if world.exit_goal and world.head[1] == 0:
        world.won = True
    src = hit_by(world)
    if src:
        hurt(world, src)                # 自己撞上危险
        if world.dead:
            return world
    move_enemies(world)
    fly_shots(world)
    if world.spawn_every and world.tick % world.spawn_every == 0:
        edge = [(x, y) for x in range(world.w) for y in (0, world.h - 1)] + \
               [(x, y) for y in range(world.h) for x in (0, world.w - 1)]
        edge = [c for c in edge if c not in world.walls and abs(c[0] - world.head[0]) + abs(c[1] - world.head[1]) >= 5]
        if edge and len([e for e in world.enemies if e.kind == "chase"]) < 6:
            x, y = world.rng.choice(edge)
            world.enemies.append(Enemy(x, y, "chase"))
    if world.dead:
        return world
    src = hit_by(world)
    if src:
        hurt(world, src)                # 危险撞上自己
    if world.invuln > 0:
        world.invuln -= 1
    if world.catch_mode:
        world.goals = landing_cells(world)
    if world.goal_move:
        moved = []
        for g in world.goals:
            if world.rng.random() < world.goal_move:
                opts = [(g[0] + dx, g[1] + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
                opts = [c for c in opts if world.free(*c) and c not in moved and c != world.head and c not in world.goals]
                g = world.rng.choice(opts) if opts else g
            moved.append(g)
        world.goals = moved
    if world.goal_life:
        for g in list(world.goals):
            world.goal_age[g] = world.goal_age.get(g, 0) + 1
            if world.goal_age[g] >= world.goal_life:      # 缩回去了，别处冒一个新的
                world.goals.remove(g)
                world.goal_age.pop(g)
                cells = world.empty_cells()
                if cells:
                    world.goals.append(world.rng.choice(cells))
        world.goal_age = {g: a for g, a in world.goal_age.items() if g in world.goals}
    world.tick += 1
    return world


def move_enemies(world: World):
    hx, hy = world.head
    new, gone = [], []
    for e in list(world.enemies):
        if e.kind == "chase":
            if world.rng.random() < 0.25:        # 追兵不是每步都追得准
                opts = [(e.x + dx, e.y + dy) for dx, dy in [(0, 1), (0, -1), (1, 0), (-1, 0)]]
            else:
                opts = sorted([(e.x + dx, e.y + dy) for dx, dy in [(0, 1), (0, -1), (1, 0), (-1, 0)]],
                              key=lambda p: abs(p[0] - hx) + abs(p[1] - hy))[:1]
            opts = [p for p in opts if 0 <= p[0] < world.w and 0 <= p[1] < world.h and p not in world.walls]
            if opts and world.tick % 2 == 0:     # 追兵比你慢一点
                e.x, e.y = world.rng.choice(opts)
        elif e.kind == "patrol":
            nx, ny = e.x + e.dx, e.y + e.dy
            if not (0 <= nx < world.w and 0 <= ny < world.h) or (nx, ny) in world.walls:
                e.dx, e.dy = -e.dx, -e.dy
                nx, ny = e.x + e.dx, e.y + e.dy
            if 0 <= nx < world.w and 0 <= ny < world.h and (nx, ny) not in world.walls:
                e.x, e.y = nx, ny
        elif e.kind == "fall":
            e.y += 1
            if e.y >= world.h:
                e.y, e.x = 0, world.rng.randrange(world.w)
        elif e.kind == "lane":
            e.x = (e.x + e.dx) % world.w
        elif e.kind == "turret":
            e.timer -= 1
            if e.timer <= 0:
                e.timer = world.rng.randint(3, 6)
                r = world.rng.random()
                if r < 0.6:   # 朝我开一枪：八个方向里最接近的那个
                    dx = (hx > e.x) - (hx < e.x)
                    dy = (hy > e.y) - (hy < e.y)
                    if dx or dy:
                        new.append(Enemy(e.x + dx, e.y + dy, "bullet", dx, dy))
                elif r < 0.8:  # 激光：横着或竖着扫过我所在的那一行 / 列，先预警两帧
                    if world.rng.random() < 0.5:
                        cells = tuple((x, hy) for x in range(world.w) if (x, hy) not in world.walls)
                    else:
                        cells = tuple((hx, y) for y in range(world.h) if (hx, y) not in world.walls)
                    new.append(Enemy(hx, hy, "beam", 0, 0, 2, cells))
                else:          # 炸弹：我身边 3×3，先预警两帧
                    cells = tuple((hx + a, hy + b) for a in (-1, 0, 1) for b in (-1, 0, 1)
                                  if 0 <= hx + a < world.w and 0 <= hy + b < world.h)
                    new.append(Enemy(hx, hy, "bomb", 0, 0, 3, cells))  # 3×3 要走两步才出得去：预警三帧
        elif e.kind == "bullet":
            e.x, e.y = e.x + e.dx, e.y + e.dy
            if not (0 <= e.x < world.w and 0 <= e.y < world.h) or (e.x, e.y) in world.walls:
                gone.append(e)
        elif e.kind in ("beam", "bomb"):
            e.timer -= 1
            if e.timer < (-1 if e.kind == "beam" else 0):
                gone.append(e)
        elif e.kind == "ball":
            nx, ny = e.x + e.dx, e.y + e.dy
            if not 0 <= nx < world.w:
                e.dx = -e.dx
                nx = e.x + e.dx
            if ny < 0:
                e.dy = -e.dy
                ny = e.y + e.dy
            e.x, e.y = nx, ny
            if e.y >= world.h - 1:
                if (e.x, world.h - 1) in world.body or (abs(e.x - hx) <= 0 and hy == world.h - 1):
                    e.dy = -1               # 接住了：弹回去
                    e.y = world.h - 2
                    world.score += 1
                else:
                    world.dead = True       # 没接住
        elif e.kind == "invader":
            if world.tick % 3 == 0:          # 一排一起横着走，碰边往下压一格
                e.x += e.dx
                if not 0 <= e.x < world.w:
                    e.x -= e.dx
                    e.dx = -e.dx
                    e.y += 1
            if world.rng.random() < 0.04:
                new.append(Enemy(e.x, e.y + 1, "bullet", 0, 1))
            if e.y >= world.h - 1:
                world.dead = True
        elif e.kind == "emitter":        # 发射器：每隔几帧打一发，每个发射器只打一种运动方式的子弹
            e.timer -= 1
            if e.timer <= 0:
                e.timer = 4
                kind = e.cells[0] if e.cells else "bullet"
                if kind == "arc":
                    new.append(Enemy(e.x, e.y + 1, "arc", world.rng.choice([-1, 1]), 0, 0))   # 横着甩出去，被重力往下拉
                elif kind == "wave":
                    new.append(Enemy(e.x, e.y + 1, "wave", 0, 1, 0))
                elif kind == "homing":
                    new.append(Enemy(e.x, e.y + 1, "homing", 0, 1, 12))
                else:
                    new.append(Enemy(e.x, e.y + 1, "bullet", 0, 1))
        elif e.kind == "wave":
            e.timer += 1
            e.y += 1
            e.x += WAVE[e.timer % len(WAVE)] - WAVE[(e.timer - 1) % len(WAVE)]
            if not (0 <= e.x < world.w and 0 <= e.y < world.h):
                gone.append(e)
        elif e.kind == "arc":            # 抛物线：横着匀速，竖着每两帧被重力拉快一点
            e.timer += 1
            e.x += e.dx
            e.y += e.dy
            if e.timer % 2 == 0:
                e.dy = min(e.dy + 1, 2)
            if not (0 <= e.x < world.w and e.y < world.h):
                gone.append(e)
        elif e.kind == "homing":         # 追踪弹：每帧朝我拐一步，飞一阵就没了
            e.timer -= 1
            ddx, ddy = hx - e.x, hy - e.y
            if abs(ddx) > abs(ddy):
                e.x += (ddx > 0) - (ddx < 0)
            else:
                e.y += (ddy > 0) - (ddy < 0)
            if e.timer <= 0:
                gone.append(e)
        elif e.kind == "path":           # 控制器自己预测的轨迹：照着走
            if e.cells:
                (e.x, e.y), e.cells = e.cells[0], e.cells[1:]
            else:
                gone.append(e)
        elif e.kind == "fruit":
            e.y += 1
            if e.y >= world.h - 1:
                if (e.x, world.h - 1) in world.body:
                    world.score += 1
                gone.append(e)
                new.append(Enemy(world.rng.randrange(world.w), 0, "fruit"))
    for e in gone:
        if e in world.enemies:
            world.enemies.remove(e)
    world.enemies.extend(new)


def landing(world, e):
    """球 / 水果会落到最下面一排的哪一格、还要几帧（球碰左右墙、顶上会反弹）。"""
    x, y, dx, dy = e.x, e.y, e.dx, (e.dy if e.kind == "ball" else 1)
    if e.kind == "fruit":
        dx = 0
    for t in range(1, 4 * world.h):
        nx, ny = x + dx, y + dy
        if not 0 <= nx < world.w:
            dx = -dx
            nx = x + dx
        if ny < 0:
            dy = -dy
            ny = y + dy
        x, y = nx, ny
        if y >= world.h - 1:
            return (x, world.h - 1), t
    return (x, world.h - 1), 4 * world.h


def landing_cells(world):
    """要接的东西的落点：先落下来的排前面。"""
    lands = sorted((landing(world, e) for e in world.enemies if e.kind in CATCH), key=lambda p: p[1])
    return [p for p, _ in lands[:2]]


# ---------- game makers ----------

def _walls_random(rng, w, h, n):
    return {(rng.randrange(w), rng.randrange(h)) for _ in range(n)}


def _maze(rng, w, h):
    """Random maze by DFS on odd cells; then knock a few extra holes so there are loops."""
    walls = {(x, y) for x in range(w) for y in range(h)}
    start = (1, 1)
    walls.discard(start)
    stack = [start]
    while stack:
        x, y = stack[-1]
        nbrs = [(x + dx, y + dy) for dx, dy in [(2, 0), (-2, 0), (0, 2), (0, -2)]
                if 0 < x + dx < w - 1 and 0 < y + dy < h - 1 and (x + dx, y + dy) in walls]
        if not nbrs:
            stack.pop()
            continue
        nx, ny = rng.choice(nbrs)
        walls.discard(((x + nx) // 2, (y + ny) // 2))
        walls.discard((nx, ny))
        stack.append((nx, ny))
    inner = [c for c in walls if 0 < c[0] < w - 1 and 0 < c[1] < h - 1]
    for c in rng.sample(inner, min(len(inner), (w * h) // 12)):
        walls.discard(c)
    return walls


def _place(world, n_goals=1, n_enemies=0, kind="chase", far=4):
    rng = world.rng
    for _ in range(n_goals):
        cells = world.empty_cells()
        world.goals.append(rng.choice(cells))
    for _ in range(n_enemies):
        hx, hy = world.head
        cells = [c for c in world.empty_cells() if abs(c[0] - hx) + abs(c[1] - hy) >= far]
        if not cells:
            break
        x, y = rng.choice(cells)
        dx, dy = rng.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
        world.enemies.append(Enemy(x, y, kind, dx, dy))


def make(game: str, rng: random.Random) -> World:
    w, h = rng.randint(8, 14), rng.randint(8, 12)
    if game in ("snake", "snake_walls", "snake_chase"):
        walls = _walls_random(rng, w, h, rng.randint(4, 12)) if game == "snake_walls" else set()
        x, y = rng.randrange(2, w - 2), rng.randrange(2, h - 2)
        walls.discard((x, y))
        n = rng.randint(1, 8)
        body = [(x - i, y) for i in range(n) if x - i >= 0 and (x - i, y) not in walls] or [(x, y)]
        world = World(w, h, walls, body, [], [], snake=True, heading="right", rng=rng)
        _place(world, 1, 1 if game == "snake_chase" else 0, "chase")
    elif game in ("maze", "pacman"):
        w, h = w | 1, h | 1
        walls = _maze(rng, w, h)
        start = rng.choice([(x, y) for x in range(w) for y in range(h) if (x, y) not in walls])
        world = World(w, h, walls, [start], [], [], rng=rng, goal_kind="exit" if game == "maze" else "coin",
                      respawn_goals=game == "maze")
        _place(world, 1 if game == "maze" else rng.randint(3, 6), 0 if game == "maze" else rng.randint(1, 3), "chase", far=5)
    elif game == "chase":
        walls = _walls_random(rng, w, h, rng.randint(6, 16))
        start = rng.choice([(x, y) for x in range(w) for y in range(h) if (x, y) not in walls])
        world = World(w, h, walls, [start], [], [], rng=rng, goal_kind="coin", diagonal=True)
        _place(world, rng.randint(1, 3), rng.randint(1, 2), "chase")
    elif game == "collect":
        walls = _walls_random(rng, w, h, rng.randint(6, 16))
        start = rng.choice([(x, y) for x in range(w) for y in range(h) if (x, y) not in walls])
        world = World(w, h, walls, [start], [], [], rng=rng, goal_kind="coin")
        _place(world, rng.randint(2, 5), rng.randint(1, 3), "patrol", far=3)
    elif game == "dodge":
        start = (rng.randrange(w), h - 1)
        world = World(w, h, set(), [start], [], [], rng=rng, goal_kind="coin", diagonal=True)
        _place(world, 1, 0)
        for _ in range(rng.randint(2, 5)):
            world.enemies.append(Enemy(rng.randrange(w), rng.randrange(h - 3), "fall"))
    elif game == "crossing":
        start = (rng.randrange(w), h - 1)
        world = World(w, h, set(), [start], [], [], rng=rng, goal_kind="exit", respawn_goals=False, exit_goal=True)
        for lane in range(1, h - 1):
            if rng.random() < 0.7:
                d = rng.choice([1, -1])
                for _ in range(rng.randint(1, 3)):
                    world.enemies.append(Enemy(rng.randrange(w), lane, "lane", d, 0))
        world.goals = [(x, 0) for x in range(w)]
    elif game == "shooter":
        walls = _walls_random(rng, w, h, rng.randint(4, 10))
        start = rng.choice([(x, y) for x in range(w) for y in range(h) if (x, y) not in walls])
        world = World(w, h, walls, [start], [], [], rng=rng, goal_kind="coin", diagonal=True)
        _place(world, rng.randint(1, 3), 0)
        for _ in range(rng.randint(1, 3)):
            cells = [c for c in world.empty_cells() if abs(c[0] - start[0]) + abs(c[1] - start[1]) >= 4]
            x, y = rng.choice(cells)
            world.enemies.append(Enemy(x, y, "turret", 0, 0, rng.randint(2, 5)))
    elif game == "arena":
        walls = _walls_random(rng, w, h, rng.randint(3, 8))
        start = rng.choice([(x, y) for x in range(w) for y in range(h) if (x, y) not in walls])
        world = World(w, h, walls, [start], [], [], rng=rng, goal_kind="coin", can_fire=True,
                      spawn_every=rng.randint(4, 8), diagonal=True, fire_dirs=tuple(DIRS8))
        _place(world, rng.randint(0, 2), rng.randint(1, 3), "chase", far=4)
    elif game == "invaders":
        start = (rng.randrange(w), h - 1)
        world = World(w, h, set(), [start], [], [], rng=rng, goal_kind="none", respawn_goals=False,
                      row_lock=h - 1, can_fire=True, fire_dirs=("up",))
        d = rng.choice([1, -1])
        for row in range(rng.randint(1, 3)):
            for x in range(1, w - 1, 2):
                if rng.random() < 0.7:
                    world.enemies.append(Enemy(x, row + 1, "invader", d, 0))
    elif game == "trapfield":
        start = (rng.randrange(w), rng.randrange(h))
        world = World(w, h, set(), [start], [], [], rng=rng, goal_kind="coin", diagonal=rng.random() < 0.5)
        _place(world, rng.randint(2, 4), 0)
        add_traps(world, rng, start, many=True)
    elif game == "whack":          # 打地鼠：地鼠冒出来几帧就缩回去，赶在缩回去前踩到
        start = (rng.randrange(w), rng.randrange(h))
        world = World(w, h, set(), [start], [], [], rng=rng, goal_kind="coin", diagonal=rng.random() < 0.5)
        world.goal_life = rng.randint(5, 8)
        _place(world, 3, rng.randint(0, 2), "patrol", far=3)
    elif game == "patterns":       # 花样弹幕：顶上几个发射器，各打一种运动方式的子弹（直线 / 波浪 / 抛物线 / 追踪），捡金币
        w = max(w, 10)
        start = (w // 2, h - 2)
        world = World(w, h, set(), [start], [], [], rng=rng, goal_kind="coin")
        kinds = rng.sample(["bullet", "wave", "arc", "homing"], rng.randint(2, 4))
        xs = rng.sample(range(1, w - 1), len(kinds))
        for x, k in zip(xs, kinds):
            world.enemies.append(Enemy(x, 0, "emitter", 0, 0, rng.randint(1, 4), (k,)))
        _place(world, 2, 0)
    elif game == "runaway":        # 奖励会自己跑，场上还有巡逻兵
        walls = _walls_random(rng, w, h, rng.randint(4, 10))
        start = rng.choice([(x, y) for x in range(w) for y in range(h) if (x, y) not in walls])
        world = World(w, h, walls, [start], [], [], rng=rng, goal_kind="coin")
        world.goal_move = 0.5
        _place(world, rng.randint(2, 3), rng.randint(1, 2), "patrol", far=3)
    elif game == "bullet_hell":    # 弹幕：四周一圈炮台一起打，边躲边捡金币
        start = (w // 2, h // 2)
        world = World(w, h, set(), [start], [], [], rng=rng, goal_kind="coin", diagonal=True)
        _place(world, 2, 0)
        edge = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] + [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
        for x, y in rng.sample(edge, rng.randint(3, 5)):
            if (x, y) not in world.goals:
                world.enemies.append(Enemy(x, y, "turret", 0, 0, rng.randint(2, 5)))
    elif game == "highway":        # 马路捡钱：两个方向都有车，钱掉在马路上
        start = (rng.randrange(w), h - 1)
        world = World(w, h, set(), [start], [], [], rng=rng, goal_kind="coin")
        for lane in range(1, h - 1):
            if rng.random() < 0.6:
                d = rng.choice([1, -1])
                for _ in range(rng.randint(1, 2)):
                    world.enemies.append(Enemy(rng.randrange(w), lane, "lane", d, 0))
        _place(world, 2, 0)
    elif game == "haunted":        # 鬼屋：迷宫 + 追兵 + 坑
        w, h = w | 1, h | 1
        walls = _maze(rng, w, h)
        start = rng.choice([(x, y) for x in range(w) for y in range(h) if (x, y) not in walls])
        world = World(w, h, walls, [start], [], [], rng=rng, goal_kind="coin")
        _place(world, rng.randint(2, 4), rng.randint(1, 2), "chase", far=5)
        add_traps(world, rng, start)
    elif game in ("catch", "paddle", "multiball", "fruit_rain", "juggle"):
        if game == "fruit_rain":
            w = rng.randint(12, 16)
        start = (rng.randrange(w), h - 1)
        world = World(w, h, set(), [start], [], [], rng=rng, goal_kind="catch", respawn_goals=False,
                      row_lock=h - 1, catch_mode=True)
        if game in ("paddle", "multiball", "juggle"):
            for _ in range(2 if game == "multiball" else 1):
                world.enemies.append(Enemy(rng.randrange(w), rng.randrange(h // 2), "ball",
                                           rng.choice([-1, 1]), rng.choice([-1, 1])))
            if game == "juggle":
                for _ in range(2):
                    world.enemies.append(Enemy(rng.randrange(w), rng.randrange(h // 2), "fruit"))
        elif game == "fruit_rain":
            for _ in range(rng.randint(4, 5)):
                world.enemies.append(Enemy(rng.randrange(w), rng.randrange(h // 2), "fruit"))
            for _ in range(rng.randint(3, 5)):
                world.enemies.append(Enemy(rng.randrange(w), rng.randrange(h // 2), "fall"))
        else:
            for _ in range(rng.randint(1, 3)):
                world.enemies.append(Enemy(rng.randrange(w), rng.randrange(h // 2), "fruit"))
            for _ in range(rng.randint(1, 3)):
                world.enemies.append(Enemy(rng.randrange(w), rng.randrange(h // 2), "fall"))
        world.goals = landing_cells(world)
    else:
        raise ValueError(game)
    return world


TRAIN_GAMES = ["snake", "snake_walls", "maze", "chase", "collect", "dodge", "shooter", "catch", "arena"]
TEST_GAMES = ["pacman", "snake_chase", "crossing", "paddle", "invaders", "trapfield"]
NEW_CATCH = ["multiball", "fruit_rain", "juggle"]
NEW_KINDS = ["whack", "bullet_hell", "highway", "haunted", "runaway", "patterns"]   # 新类型，从没训练过   # 新拼出来的接球玩法，从没训练过


# ---------- shared measurements (the converter and the teacher both use them) ----------

def bfs(world: World, start, targets, limit=400):
    """Steps from start to the nearest target over free cells (ignoring enemies). None if unreachable."""
    targets = set(targets)
    if not targets:
        return None
    seen, q = {start}, deque([(start, 0)])
    while q:
        (x, y), d = q.popleft()
        if (x, y) in targets:
            return d
        if d > limit:
            break
        for dx, dy in [(0, 1), (0, -1), (1, 0), (-1, 0)]:
            n = (x + dx, y + dy)
            if n not in seen and (world.free(*n) or n in targets):
                seen.add(n)
                q.append((n, d + 1))
    return None


def room(world: World, start, cap=200):
    """How many cells can be reached from start (flood fill): small = a trap."""
    seen, q = {start}, deque([start])
    while q and len(seen) < cap:
        x, y = q.popleft()
        for dx, dy in [(0, 1), (0, -1), (1, 0), (-1, 0)]:
            n = (x + dx, y + dy)
            if n not in seen and world.free(*n):
                seen.add(n)
                q.append(n)
    return len(seen)


# ---------- 元素随机组合：每一局都是一个没人见过的游戏 ----------

ENEMY_KINDS = ["chase", "patrol", "fall", "lane", "turret", "invader"]


SCENES = [("catch", 0.15), ("chase", 0.2), ("shoot", 0.15), ("traffic", 0.15), ("snake", 0.15),
          ("calm", 0.1), ("mixed", 0.1)]


def make_random(rng: random.Random) -> World:
    """先按局面类型分好比例（每类都练得够），再随机组合地形、目标、危险、能不能开火。
    考试用的具体游戏不在这里出现。"""
    scene = rng.choices([n for n, _ in SCENES], [p for _, p in SCENES])[0]
    w, h = rng.randint(7, 15), rng.randint(7, 13)
    bottom = scene == "catch" or (scene in ("traffic", "mixed") and rng.random() < 0.2)
    terrain = "open" if bottom else rng.choices(["open", "walls", "maze"], [0.3, 0.5, 0.2])[0]
    if terrain == "maze":
        w, h = w | 1, h | 1
        walls = _maze(rng, w, h)
    elif terrain == "walls":
        walls = _walls_random(rng, w, h, rng.randint(3, (w * h) // 5))
    else:
        walls = set()
    snake = scene == "snake"
    cells = [(x, y) for x in range(w) for y in range(h) if (x, y) not in walls]
    start = (rng.randrange(w), h - 1) if bottom else rng.choice(cells)
    walls.discard(start)
    body = [start]
    if snake:
        for i in range(1, rng.randint(1, 8)):
            c = (start[0] - i, start[1])
            if c[0] < 0 or c in walls:
                break
            body.append(c)
    world = World(w, h, walls, body, [], [], snake=snake, heading="right", rng=rng,
                  row_lock=h - 1 if bottom else -1, diagonal=not snake and not bottom and rng.random() < 0.4)
    if scene == "catch":
        world.catch_mode, world.respawn_goals = True, False
        for _ in range(rng.randint(1, 2)):
            kind = rng.choice(["ball", "fruit"])
            world.enemies.append(Enemy(rng.randrange(w), rng.randrange(h // 2), kind,
                                       rng.choice([-1, 1]) if kind == "ball" else 0, 1 if kind == "ball" else 0))
    elif not bottom and rng.random() < 0.12:
        world.exit_goal, world.respawn_goals = True, False
        world.goals = [(x, 0) for x in range(w) if (x, 0) not in walls]
    elif rng.random() < 0.85:
        _place(world, rng.randint(1, 5), 0)
    pool = {"chase": ["chase"], "shoot": ["turret"], "traffic": ["lane", "fall"], "snake": ENEMY_KINDS + [None, None],
            "calm": [None], "mixed": ENEMY_KINDS, "catch": ["fall", None, None]}[scene]
    kinds = {k for k in rng.sample(pool, min(len(pool), rng.randint(1, 3))) if k}
    if scene == "mixed":
        kinds |= set(rng.sample(ENEMY_KINDS, 2))
    for kind in kinds:
        for _ in range(rng.randint(1, 3)):
            free = [c for c in world.empty_cells() if max(abs(c[0] - start[0]), abs(c[1] - start[1])) >= 3]
            if not free:
                break
            x, y = rng.choice(free)
            if kind == "fall":
                y = rng.randrange(max(1, h - 3))
            if kind == "invader":
                y = rng.randrange(max(1, h // 2))
            d = rng.choice([1, -1])
            dx, dy = rng.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
            world.enemies.append(Enemy(x, y, kind, d if kind in ("lane", "invader") else dx,
                                       0 if kind in ("lane", "invader") else dy, rng.randint(2, 5) if kind == "turret" else 0))
    if (scene in ("shoot", "chase", "mixed") and rng.random() < 0.5) or rng.random() < 0.1:
        world.can_fire = True
        world.fire_dirs = ("up",) if bottom else tuple(rng.choice([DIRS4, DIRS8]))
        if rng.random() < 0.3 and not bottom:
            world.spawn_every = rng.randint(4, 9)
    if not bottom and rng.random() < 0.3:
        add_traps(world, rng, start)
    if world.catch_mode:
        world.goals = landing_cells(world)
    return world


def add_traps(world, rng, start, many=False):
    """撒坑洞和定时陷阱：离出生点至少两格，不堵死目标（堵死的那个拿掉）。"""
    free = [c for c in world.empty_cells() if max(abs(c[0] - start[0]), abs(c[1] - start[1])) >= 2]
    rng.shuffle(free)
    n_pit = rng.randint(2, 8) if not many else len(free) // 6
    n_spike = rng.randint(0, 5) if not many else len(free) // 8
    for c in free[:n_pit]:
        world.pits.add(c)
        if world.goals and bfs(world, start, world.goals) is None:
            world.pits.discard(c)
    for c in free[n_pit:n_pit + n_spike]:
        period = rng.randint(3, 6)
        world.spikes[c] = (period, rng.randrange(period), rng.randint(1, period - 1))
