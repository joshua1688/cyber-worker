"""Teacher (looks ahead, scores moves and shots), state encoder (state -> text and option features), safety shield.

Two decisions every tick:
  move: 8 directions + stay        fire: none + 8 directions (only in games that can attack)
"""
from __future__ import annotations

import math

from .grid_sim import (
    CATCH,
    DEADLY,
    DELTA,
    DIAG,
    OPPOSITE,
    SHOOTABLE,
    World,
    bfs,
    deadly_cells,
    fires,
    landing,
    move_enemies,
    moves,
    room,
    step,
    warned_cells,
)

DEPTH, ROLLOUTS, TEMP = 4, 6, 3.0
DISCOUNT = 0.9   # 越早拿到的分越值钱：晚一帧打九折
DEATH, TRAP, EAT = 100.0, 30.0, 10.0
NAMES = {"up": "Up", "down": "Down", "left": "Left", "right": "Right", "up_left": "Up-left",
         "up_right": "Up-right", "down_left": "Down-left", "down_right": "Down-right", "stay": "Stay"}


def real_move(world: World, a: str) -> str:
    """蛇不能停也不能掉头（都等于接着往前）；不能斜走的游戏，斜方向等于不动。"""
    if world.snake:
        if a == "stay" or a in DIAG or (a == OPPOSITE.get(world.heading) and len(world.body) > 1):
            return world.heading
        return a
    if a in DIAG and not world.diagonal:
        return "stay"
    return a


def target_of(world: World, a: str):
    dx, dy = DELTA[real_move(world, a)]
    return world.head[0] + dx, world.head[1] + dy


# ---------- what is dangerous when ----------

def next_enemy_cells(world: World):
    """下一帧会致命的格子：会动的危险挪过去以后的位置、马上发射的激光、马上爆炸的炸弹；
    子弹经过的路也算；追兵按最坏情况（周围八格都可能）。"""
    c = world.copy()
    move_enemies(c)
    cells = deadly_cells(c)
    for e in world.enemies:
        if e.kind == "chase":
            cells |= {(e.x + dx, e.y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        if e.kind == "bullet":
            cells |= {(e.x + e.dx, e.y + e.dy), (e.x + 2 * e.dx, e.y + 2 * e.dy)}
    return cells


def soon_cells(world: World):
    """两帧以后才会致命的格子（预警中的激光、炸弹范围）。"""
    return warned_cells(world)


def shield(world: World, a: str) -> str:
    """安全屏蔽（shield）：这一步会撞墙 / 撞自己 / 撞上马上要过来的东西，就换成剩余空间最大的安全方向。"""
    danger = next_enemy_cells(world) | deadly_cells(world)

    def safe(x):
        n = target_of(world, x)
        if real_move(world, x) == "stay":
            return world.head not in danger
        return world.free(*n) and n not in danger

    if safe(a):
        return a
    options = [x for x in moves(world) if safe(x)]
    if not options:
        return a
    return max(options, key=lambda x: room(world, target_of(world, x)))


# ---------- attack ----------

def in_line(world: World, d: str, reach: int = 8):
    """朝这个方向，第一个能打的敌人现在离多远（墙后面的不算）。"""
    dx, dy = DELTA[d]
    x, y = world.head
    targets = {(e.x, e.y) for e in world.enemies if e.kind in SHOOTABLE}
    for k in range(1, reach + 1):
        x, y = x + dx, y + dy
        if not (0 <= x < world.w and 0 <= y < world.h) or (x, y) in world.walls:
            return None
        if (x, y) in targets:
            return k
    return None


def fire_outcome(world: World, d: str, horizon: int = 6):
    """预判：现在朝这个方向开火，子弹按射速飞、敌人按它的速度和方向走，几帧后打中（打不中 None）。"""
    c = world.copy()
    c.cooldown = 0
    start = c.score
    step(c, "stay", d)
    for t in range(1, horizon + 1):
        if c.score > start:
            return t
        if c.dead:
            return None
        step(c, "stay")
    return None


def fire_hint(world: World, d: str) -> str:
    now = fire_outcome(world, d)
    if now:
        return f"hits in {now} ticks."
    later = world.copy()
    later.cooldown = 0
    step(later, "stay")
    if not later.dead and fire_outcome(later, d):
        return "misses now, hits if fired next tick."
    return "misses (enemy will move away)." if in_line(world, d) else "nothing in line."


def best_fire(world: World) -> str:
    """能打中就打最快打中的那个方向，不然不开火。"""
    if not world.can_fire or world.cooldown:
        return "none"
    hits = [(fire_outcome(world, d), d) for d in world.fire_dirs]
    hits = [(t, d) for t, d in hits if t]
    return min(hits)[1] if hits else "none"


# ---------- rollouts ----------

def greedy_move(world: World) -> str:
    """前瞻搜索时的默认走法（rollout policy）：朝最近的目标走 + 安全屏蔽（shield）。"""
    best, best_d = "stay", math.inf
    for a in moves(world):
        if a == "stay":
            continue
        n = target_of(world, a)
        if not world.free(*n) or n in deadly_cells(world):
            continue
        d = bfs(world, n, world.goals) if world.goals else 0
        d = 50 if d is None else d
        if d < best_d:
            best, best_d = a, d
    return shield(world, best)


def value(world: World, t: int) -> float:
    if world.dead:
        return -DEATH * (1.0 - 0.1 * t)          # 越早死扣得越多
    v = 3 * EAT if world.won else 0.0
    if world.goals:
        d = bfs(world, world.head, world.goals)
        v -= 2.0 * (d if d is not None else 30)
    if room(world, world.head, cap=60) < len(world.body) + 3:
        v -= TRAP                                 # 把自己困住了
    bad = [e for e in world.enemies if e.kind in DEADLY]
    if bad:
        de = min(max(abs(e.x - world.head[0]), abs(e.y - world.head[1])) for e in bad)
        v -= 6.0 / (de + 1)
    if world.head in warned_cells(world):
        v -= 20.0                                 # 站在预警范围里
    return v


def rollout(world: World, move: str, fire: str) -> float:
    total = 0.0
    for _ in range(ROLLOUTS):
        w = world.copy()
        step(w, move, fire)
        if w.goals and not w.dead:  # 第一步就离目标更近的更好（后面几步谁都能追上，分不出来）
            d1 = bfs(w, w.head, w.goals)
            total -= 1.0 * (d1 if d1 is not None else 30)
        gained, last, t = EAT * (w.score - world.score), w.score, 1
        while t < DEPTH and not (w.dead or w.won):
            step(w, greedy_move(w), best_fire(w))
            gained += EAT * (w.score - last) * DISCOUNT ** t
            last = w.score
            t += 1
        total += value(w, t) + gained
    return total / ROLLOUTS


def scores(world: World) -> dict:
    """两道题各自的分数：走法配上默认的打法；打法配上最好的走法。"""
    auto_fire = best_fire(world)
    move_sc = {}
    for a in moves(world):
        move_sc[a] = rollout(world, a, auto_fire) if real_move(world, a) == a else -math.inf
    out = {"move": move_sc}
    if world.can_fire:
        best_m = max(move_sc, key=move_sc.get)
        fire_sc = {f: (rollout(world, best_m, f) if (f == "none" or world.cooldown == 0) else -math.inf)
                   for f in fires(world)}
        if world.cooldown:
            fire_sc["none"] = 0.0
        out["fire"] = fire_sc
    return out


def probs(sc: dict) -> dict:
    m = max(v for v in sc.values() if v > -math.inf)
    e = {a: (math.exp((v - m) / TEMP) if v > -math.inf else 0.0) for a, v in sc.items()}
    z = sum(e.values())
    return {a: round(v / z, 4) for a, v in e.items()}


def decide(world: World):
    """教师模型自己玩：两道题各取最好的，走法过一遍安全屏蔽。"""
    sc = scores(world)
    m = max(sc["move"], key=sc["move"].get)
    f = max(sc["fire"], key=sc["fire"].get) if "fire" in sc else "none"
    return shield(world, m), f


# ---------- converter: world -> facts -> text ----------

def path_dist(world: World, sources, cap=60):
    """从这些格子同时出发，沿路走到每一格要几步（墙挡着要绕）。"""
    from collections import deque
    dist = {}
    q = deque()
    for c in sources:
        if 0 <= c[0] < world.w and 0 <= c[1] < world.h:
            dist[c] = 0
            q.append(c)
    while q:
        x, y = q.popleft()
        d = dist[(x, y)]
        if d >= cap:
            continue
        for dx, dy in [(0, 1), (0, -1), (1, 0), (-1, 0)]:
            n = (x + dx, y + dy)
            if n not in dist and 0 <= n[0] < world.w and 0 <= n[1] < world.h and n not in world.walls:
                dist[n] = d + 1
                q.append(n)
    return dist


def my_area(world: World, start, enemy_dist, cap=60):
    """我的地盘：从这一格出发，有多少格是我比所有追兵都先到的（越小越容易被堵死）。"""
    from collections import deque
    seen, q, n = {start: 0}, deque([start]), 0
    while q and n < cap:
        c = q.popleft()
        d = seen[c]
        if enemy_dist.get(c, 999) <= d:
            continue
        n += 1
        x, y = c
        for dx, dy in [(0, 1), (0, -1), (1, 0), (-1, 0)]:
            m = (x + dx, y + dy)
            if m not in seen and world.free(*m):
                seen[m] = d + 1
                q.append(m)
    return n


def move_facts(world: World, a: str, danger_next, danger_soon, bad, chase_dist=None) -> dict:
    """走这一步的后果（跟游戏无关的几个数）。"""
    ra = real_move(world, a)
    f = {"allowed": ra == a, "stay": a == "stay", "blocked": False, "hit_next": False, "hit_soon": False,
         "open": 0, "target": None, "reach": True, "room": 0, "danger": None, "chaser": None, "area": None,
         "in_time": None, "pit": False, "tight": False, "tail": None}
    if not f["allowed"]:
        return f
    n = world.head if a == "stay" else target_of(world, a)
    if a != "stay" and n in world.pits:
        f["pit"] = True                                  # 前面是坑：踩进去就死
        return f
    if a != "stay" and not world.free(*n):
        f["blocked"] = True
        return f
    f["hit_next"] = n in danger_next
    f["hit_soon"] = n in danger_soon
    if a != "stay":
        dx, dy = DELTA[a]
        x, y = n
        while world.free(x, y) and f["open"] < 20:
            f["open"] += 1
            x, y = x + dx, y + dy
    if world.goals:
        d = bfs(world, n, world.goals)
        f["target"], f["reach"] = d, d is not None
        catch = [landing(world, e)[1] for e in world.enemies if e.kind in CATCH]
        if catch and d is not None:
            f["in_time"] = d <= min(catch) - 1          # 走过去的时候它还没落地
    f["room"] = room(world, n, cap=60)
    if world.snake and len(world.body) > 2:
        f["tight"] = f["room"] < len(world.body) + 2           # 空间比身体还小：钻进去出不来
        after = world.copy()
        step(after, a)
        if not after.dead:
            tail = after.body[-1]                               # 走过去以后还能沿路追到自己的尾巴吗
            f["tail"] = bfs(after, after.head, [tail]) is not None or after.head == tail
        else:
            f["tail"] = False
    if bad:
        f["danger"] = min(max(abs(e.x - n[0]), abs(e.y - n[1])) for e in bad)
    if chase_dist is not None:
        f["chaser"] = chase_dist.get(n, 60)              # 追兵沿路过来要几步
        f["area"] = my_area(world, n, chase_dist)        # 我的地盘
    return f


def move_text(a: str, f: dict) -> str:
    if not f["allowed"]:
        return "not allowed"
    if f.get("pit"):
        return "PIT, fall and die"
    if f["blocked"]:
        return "blocked"
    parts = ["HIT next tick" if f["hit_next"] else "hit in 2 ticks" if f["hit_soon"] else "safe"]
    if not f["stay"]:
        parts.append(f"open {f['open']}")
    if f["target"] is not None:
        parts.append(f"target {f['target']}")
    elif not f["reach"]:
        parts.append("target unreachable")
    if f.get("in_time") is not None:
        parts.append("in time" if f["in_time"] else "too late")
    parts.append(f"room {f['room'] if f['room'] < 60 else '60+'}" + (" (smaller than my body)" if f.get("tight") else ""))
    if f.get("tail") is not None:
        parts.append("can reach my tail" if f["tail"] else "CANNOT reach my tail")
    if f["danger"] is not None:
        parts.append(f"danger {f['danger']}")
    if f.get("chaser") is not None:
        parts.append(f"chaser {f['chaser']} steps, my area {f['area'] if f['area'] < 60 else '60+'}")
    return ", ".join(parts)


def fire_facts(world: World, d: str) -> dict:
    if d == "none":
        return {"none": True, "ready": world.cooldown == 0, "hit_in": None, "later": False}
    now = fire_outcome(world, d) if world.cooldown == 0 else None
    later = False
    if not now and world.cooldown == 0:
        c = world.copy()
        c.cooldown = 0
        step(c, "stay")
        later = not c.dead and bool(fire_outcome(c, d))
    return {"none": False, "ready": world.cooldown == 0, "hit_in": now, "later": later}


def fire_text(d: str, f: dict) -> str:
    if f["none"]:
        return "do not shoot"
    if not f["ready"]:
        return "weapon not ready"
    if f["hit_in"]:
        return f"hits in {f['hit_in']} ticks"
    return "misses, hits if fired next tick" if f["later"] else "misses"


def facts(world: World) -> dict:
    """每个选项的后果：走法一道题，能攻击的游戏再加打法一道题。"""
    danger_next, danger_soon = next_enemy_cells(world), soon_cells(world)
    bad = [e for e in world.enemies if e.kind in DEADLY or e.armed]
    chasers = [(e.x, e.y) for e in world.enemies if e.kind == "chase"]
    chase_dist = path_dist(world, chasers) if chasers else None
    out = {"move": {a: move_facts(world, a, danger_next, danger_soon, bad, chase_dist) for a in moves(world)}}
    if world.can_fire:
        out["fire"] = {d: fire_facts(world, d) for d in fires(world)}
    return out


def describe(world: World, view: int = 3) -> str:
    """整体情况：我是什么、能做什么、目标、危险、要接的东西、一小块地图。每个动作的后果写在选项里。"""
    hx, hy = world.head
    lines = []
    if world.snake:
        lines.append(f"Me: snake, length {len(world.body)}, moving {world.heading}, cannot stop or reverse.")
    else:
        lines.append("Me: one cell. " + ("I move in 8 directions." if world.diagonal else "I move up, down, left, right."))
    if world.row_lock >= 0:
        lines.append("I can only move left and right on the bottom row.")
    if world.can_fire:
        ready = "ready" if world.cooldown == 0 else f"ready in {world.cooldown} ticks"
        lines.append(f"Weapon: {ready}. I can move and shoot in the same tick.")
    if world.goals:
        g = min(world.goals, key=lambda p: abs(p[0] - hx) + abs(p[1] - hy))
        dx, dy = g[0] - hx, g[1] - hy
        side = ([f"{abs(dx)} {'right' if dx > 0 else 'left'}"] if dx else []) + \
               ([f"{abs(dy)} {'down' if dy > 0 else 'up'}"] if dy else [])
        lines.append(f"Target: {', '.join(side) or 'here'}." + (" Goal is the top row." if world.exit_goal else ""))
    bad = [e for e in world.enemies if e.kind not in CATCH and e.kind != "shot"]
    if bad:
        parts = []
        for e in sorted(bad, key=lambda e: abs(e.x - hx) + abs(e.y - hy))[:3]:
            ex, ey = e.x - hx, e.y - hy
            how = {"chase": "chasing me", "patrol": "patrolling", "fall": "falling", "lane": "moving sideways",
                   "turret": "shooter", "bullet": "fast shot", "beam": "laser", "bomb": "blast area",
                   "invader": "enemy moving sideways"}.get(e.kind, "moving thing")
            if e.kind in ("beam", "bomb"):
                how += " now" if e.armed else f" in {e.timer} ticks"
            parts.append(f"{abs(ex)}{'R' if ex >= 0 else 'L'} {abs(ey)}{'D' if ey >= 0 else 'U'} {how}")
        lines.append("Dangers: " + "; ".join(parts) + ".")
    catch = [e for e in world.enemies if e.kind in CATCH]
    if catch:
        parts = []
        for e in sorted(catch, key=lambda e: landing(world, e)[1])[:2]:
            (lx, _), t = landing(world, e)
            parts.append(f"lands {abs(lx - hx)} {'right' if lx > hx else 'left' if lx < hx else 'here'} in {t} ticks")
        lines.append("To catch: " + "; ".join(parts) + ".")
    danger = next_enemy_cells(world) | soon_cells(world)
    rows = []
    gs, es, body = set(world.goals), deadly_cells(world), set(world.body[1:])
    for y in range(hy - view, hy + view + 1):
        row = ""
        for x in range(hx - view, hx + view + 1):
            c = (x, y)
            row += ("@" if c == (hx, hy) else
                    "#" if not (0 <= x < world.w and 0 <= y < world.h) or c in world.walls else
                    "O" if c in world.pits else
                    "E" if c in es else "!" if c in danger else "o" if c in body else "*" if c in gs else ".")
        rows.append(row)
    lines.append("Map (@ me, * target, # wall, O pit, o body, E danger, ! danger soon): " + "/".join(rows))
    return "\n".join(lines)


def questions(world: World, fx: dict | None = None) -> dict:
    """选项说明就是后果：策略只需要学「什么样的后果最好」，跟是什么游戏无关。"""
    fx = fx or facts(world)
    q = {"move": {"type": "choice",
                  "instructions": "Pick the move with the best outcome: never blocked or hit, then closer to the target.",
                  "criteria": {a: move_text(a, f) for a, f in fx["move"].items()}}}
    if "fire" in fx:
        q["fire"] = {"type": "choice",
                     "instructions": "Pick where to shoot: only a shot that hits, else do not shoot.",
                     "criteria": {d: fire_text(d, f) for d, f in fx["fire"].items()}}
    return q
