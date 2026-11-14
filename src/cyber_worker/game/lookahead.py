"""Low-level controller = short lookahead on the converted world + a small learned value net at the leaves + shield.

  python lookahead.py gen 20000      # value targets: from random-world states, the teacher plays 12 ticks; the real outcome
  python lookahead.py train          # fit the value net (numpy)
  python lookahead.py play           # compare on unseen games: search+value, small policy network, teacher
"""
import math
import multiprocessing as mp
import random
import sys
import time

import numpy as np

from . import grid_sim, teacher
from .grid_sim import CATCH, DEADLY, World, bfs, landing, room, step, warned_cells
from .paths import MODELS  # 训练数据写在用户目录；用的网络随包带
from .paths import TRAIN as HERE

GOAL_MEAN = 0.0909000039100647  # 训练数据里「离目标多近」的平均值：网络输入要减掉它（原来每次从训练数据现算）
HORIZON, GAMMA = 12, 0.9
DEATH, EAT = 100.0, 10.0
DEPTH, ROLLOUTS = 3, 6
RANDOM_KINDS = {"chase", "turret", "invader"}   # 会随机出招的东西：要多推几次
HID = 64
STOP_ON_EAT = True   # 前瞻搜索里吃到就停
TRAPPED = 60.0     # 把自己圈住扣的分
TIE = 0.0          # 差几分以内算「差不多」


# ---------- what a state looks like, game-free ----------

def state_vec(w: World):
    """整体局面的通用特征：还有几条安全的路、空间够不够、追兵多近、离目标多远、离坑多近……"""
    if w.dead:
        return None
    hx, hy = w.head
    danger_next = teacher.next_enemy_cells(w)
    safe = 0
    for a in grid_sim.moves(w):
        n = teacher.target_of(w, a)
        if teacher.real_move(w, a) == "stay":
            safe += w.head not in danger_next
        elif w.free(*n) and n not in danger_next:
            safe += 1
    r = room(w, w.head, cap=60)
    d_goal = bfs(w, w.head, w.goals) if w.goals else None
    chasers = [(e.x, e.y) for e in w.enemies if e.kind == "chase"]
    cd = teacher.path_dist(w, chasers) if chasers else None
    bad = [e for e in w.enemies if e.kind in DEADLY or e.armed]
    near_bad = min((max(abs(e.x - hx), abs(e.y - hy)) for e in bad), default=None)
    near8 = [(hx + dx, hy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
    pits = sum(c in w.pits for c in near8)
    spikes = sum(c in w.spikes for c in near8)
    tail = None
    if w.snake and len(w.body) > 2:
        tail = bfs(w, w.head, [w.body[-1]]) is not None
    land = [landing(w, e)[1] for e in w.enemies if e.kind in CATCH]
    in_time = (d_goal is not None and land and d_goal <= min(land) - 1) if land else None
    bullets = sum(1 for e in w.enemies if e.kind == "bullet" and max(abs(e.x - hx), abs(e.y - hy)) <= 3)
    fire_now = w.can_fire and w.cooldown == 0 and teacher.best_fire(w) != "none"
    return np.array([
        1.0, safe / 9.0, float(safe == 0), float(safe == 1),
        r / 60.0, float(r < len(w.body) + 2), float(r < 10),
        (d_goal / 30.0) if d_goal is not None else 0.0, float(not w.goals), float(bool(w.goals) and d_goal is None),
        (cd.get(w.head, 60) / 20.0) if cd else 1.0, float(bool(cd) and cd.get(w.head, 60) <= 2),
        (teacher.my_area(w, w.head, cd) / 60.0) if cd else 1.0,
        (near_bad / 10.0) if near_bad is not None else 1.0, float(near_bad is not None and near_bad <= 1),
        float(w.head in danger_next), float(w.head in warned_cells(w)),
        pits / 8.0, spikes / 8.0,
        float(w.snake), len(w.body) / 20.0, float(tail is False), float(tail is True),
        float(in_time is True), float(in_time is False), (min(land) / 20.0) if land else 0.0,
        float(w.can_fire), w.cooldown / 3.0, float(fire_now),
        len(bad) / 6.0, bullets / 4.0, float(w.row_lock >= 0), float(w.diagonal), float(w.exit_goal),
    ], np.float32)


# ---------- value targets ----------

def outcome(w: World, horizon=HORIZON):
    """教师模型从这里接着玩 horizon 帧的真实结果：越早吃到越值钱，死了扣分（越早死扣越多）。按 1/100 缩放。"""
    g, last = 0.0, w.score
    for t in range(horizon):
        m, f = teacher.decide(w)
        step(w, m, f)
        if w.dead:
            return (g - DEATH * GAMMA ** t) / 100.0
        g += EAT * (w.score - last) * GAMMA ** t
        last = w.score
        if w.won:
            return (g + 3 * EAT * GAMMA ** t) / 100.0
    return g / 100.0


def gen_job(args):
    seed, n = args
    rng = random.Random(seed)
    out = []
    ep = 0
    while len(out) < n:
        w = grid_sim.make_random(random.Random(seed * 104729 + ep))
        ep += 1
        for _ in range(80):
            v = state_vec(w)
            if v is not None and rng.random() < 0.35:
                out.append((v.tolist(), outcome(w.copy())))
            if rng.random() < 0.3:
                m, f = teacher.shield(w, rng.choice(grid_sim.moves(w))), rng.choice(grid_sim.fires(w))
            else:
                m, f = teacher.decide(w)
            step(w, m, f)
            if w.dead or w.won or len(out) >= n:
                break
    return out


def gen(total):
    jobs = [(900000 + i, 250) for i in range(total // 250)]
    rows, t = [], time.time()
    with mp.Pool(max(1, mp.cpu_count() - 2)) as pool:
        for part in pool.imap_unordered(gen_job, jobs):
            rows += part
            if len(rows) % 2500 < 250:
                print(f"{len(rows)} 条, {time.time() - t:.0f} 秒", flush=True)
    X = np.array([r[0] for r in rows], np.float32)
    y = np.array([r[1] for r in rows], np.float32)
    np.savez(HERE / "data" / "value.npz", X=X, y=y)
    print("写好", len(y), "条；结果平均", float(y.mean()), "死掉的比例", float((y < -0.3).mean()))


# ---------- value net ----------

def train(epochs=40, lr=2e-3, seed=0):
    d = np.load(HERE / "data" / "value.npz")
    X, y = d["X"], d["y"]
    rng = np.random.default_rng(seed)
    idx = rng.permutation(len(y))
    cut = int(0.9 * len(y))
    tr, va = idx[:cut], idx[cut:]
    W1 = rng.normal(0, 0.2, (X.shape[1], HID)).astype(np.float32)
    b1 = np.zeros(HID, np.float32)
    w2 = rng.normal(0, 0.2, HID).astype(np.float32)
    b2 = np.float32(0)
    params = [W1, b1, w2]
    m = [np.zeros_like(p) for p in params] + [0.0]
    v = [np.zeros_like(p) for p in params] + [0.0]
    t = 0
    for ep in range(epochs):
        rng.shuffle(tr)
        for k in range(0, len(tr), 256):
            b = tr[k:k + 256]
            h = np.maximum(0, X[b] @ W1 + b1)
            pred = h @ w2 + b2
            e = pred - y[b]
            g_w2 = h.T @ e / len(b)
            g_b2 = e.mean()
            dh = np.outer(e, w2) * (h > 0)
            g_W1 = X[b].T @ dh / len(b)
            g_b1 = dh.mean(0)
            t += 1
            for i, (p, g) in enumerate(((W1, g_W1), (b1, g_b1), (w2, g_w2))):
                m[i] = 0.9 * m[i] + 0.1 * g
                v[i] = 0.999 * v[i] + 0.001 * g * g
                p -= lr * (m[i] / (1 - 0.9 ** t)) / (np.sqrt(v[i] / (1 - 0.999 ** t)) + 1e-8)
            m[3] = 0.9 * m[3] + 0.1 * g_b2
            v[3] = 0.999 * v[3] + 0.001 * g_b2 * g_b2
            b2 -= lr * (m[3] / (1 - 0.9 ** t)) / (math.sqrt(v[3] / (1 - 0.999 ** t)) + 1e-8)
        if ep in (0, epochs // 2, epochs - 1):
            pv = np.maximum(0, X[va] @ W1 + b1) @ w2 + b2
            print(f"  第 {ep + 1} 轮  验证误差 {float(np.abs(pv - y[va]).mean()):.3f}"
                  f"  （只猜平均数的误差 {float(np.abs(y[va] - y[tr].mean()).mean()):.3f}）")
    np.savez(HERE / "value_net.npz", W1=W1, b1=b1, w2=w2, b2=b2)


_V = None
_GOAL_MEAN = 0.0


def value(w: World, goal_blind=False) -> float:
    global _V, _GOAL_MEAN
    if _V is None:
        _V = np.load(MODELS / "value_net.npz")
        _GOAL_MEAN = GOAL_MEAN
    x = state_vec(w)
    if x is None:
        return -DEATH / 100.0
    if goal_blind:      # 离目标多远按平均算；有没有路、空间够不够照旧
        x[7], x[8], x[9] = _GOAL_MEAN, 0.0, 0.0
    return float(np.maximum(0, x @ _V["W1"] + _V["b1"]) @ _V["w2"] + _V["b2"])


# ---------- the low-level controller ----------

def rollout(world: World, move: str, fire: str) -> float:
    total = 0.0
    n = ROLLOUTS if (world.spawn_every or any(e.kind in RANDOM_KINDS for e in world.enemies)) else 1  # 没有随机的东西，推一次就够
    for _ in range(n):
        w = world.copy()
        g, last = 0.0, w.score
        ate = False
        step(w, move, fire)
        t = 0
        while True:
            if w.dead:
                g -= DEATH * GAMMA ** t
                break
            g += EAT * (w.score - last) * GAMMA ** t
            if STOP_ON_EAT and w.score > last:
                ate = True      # 吃到以后接着推，看危险；最后打分时不看新目标刷在哪
            last = w.score
            if w.won:
                g += 3 * EAT * GAMMA ** t
                break
            t += 1
            if t >= DEPTH:
                g += 100.0 * value(w, goal_blind=ate) * GAMMA ** t   # 推到这里停下：剩下的交给价值网络估值
                break
            step(w, teacher.greedy_move(w), teacher.best_fire(w))
        total += g
    return total / n


def trapped(world: World, move: str) -> bool:
    """蛇走这一步以后，头还能不能走到尾巴；走不到、剩下的空间也不够身子长，就是把自己圈住了。"""
    w = world.copy()
    w.respawn_goals = False
    step(w, move, "none")
    if w.dead:
        return True
    if bfs(w, w.head, [w.body[-1]]) is not None:
        return False
    return room(w, w.head, cap=len(w.body) + 2) < len(w.body) + 1


def decide(world: World):
    auto_fire = teacher.best_fire(world)
    sc = {a: rollout(world, a, auto_fire) for a in grid_sim.moves(world) if teacher.real_move(world, a) == a}
    if world.snake and len(world.body) > 3:
        for a in sc:
            sc[a] -= TRAPPED * trapped(world, a)
    m = max(sc, key=sc.get)
    if world.goals and TIE > 0:     # 分数差不多（都安全）时，挑离目标最近的那条路，别兜圈子
        near = [a for a in sc if sc[a] >= sc[m] - TIE]
        def dist(a):
            n = teacher.target_of(world, a)
            if not world.free(*n):
                return 999
            d = bfs(world, n, world.goals)
            return 999 if d is None else d
        m = min(near, key=lambda a: (dist(a), -sc[a]))
    f = "none"
    if world.can_fire and world.cooldown == 0:
        fs = {x: rollout(world, m, x) for x in grid_sim.fires(world)}
        f = max(fs, key=fs.get)
    return teacher.shield(world, m), f


def compare():
    from . import eval_policy_net, evaluate
    gs = ["snake", "snake_walls"] + grid_sim.TEST_GAMES
    res = {"前瞻搜索+价值网络": evaluate.play(lambda w, r: decide(w), gs),
           "只用策略网络": evaluate.play(eval_policy_net.small, gs),
           "教师模型": evaluate.play(evaluate.teach, gs)}
    print(f"{'没见过的游戏':12s}" + "".join(f"| {n:^20s}" for n in res))
    print(f"{'':12s}" + "| 死亡率  得分   ms    " * len(res))
    for g in gs:
        print(f"{g:12s}" + "".join(f"| {res[n][g][0]:5.0%} {res[n][g][1]:6.1f} {res[n][g][3]:5.1f} " for n in res))


if __name__ == "__main__":
    {"gen": lambda: gen(int(sys.argv[2])), "train": train, "play": compare}[sys.argv[1]]()
