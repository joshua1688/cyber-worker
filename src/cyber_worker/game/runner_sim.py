"""2D side-scroll runner: gravity, jump, crouch. Same low-level controller structure as top-down:
teacher = exhaustive search over jump / crouch timing (everything ahead is on screen),
low-level controller = short lookahead + small learned value net + shield.

  python runner_sim.py gen 20000 | train | play
"""
from __future__ import annotations

import math
import multiprocessing as mp
import random
import sys
import time
from dataclasses import dataclass, field

import numpy as np

from .paths import MODELS
from .paths import TRAIN as HERE

ACTS = ["none", "jump", "crouch"]
ARC = [1, 2, 3, 3, 2, 1]          # 跳起来以后每一帧的高度（0 = 地面），一共在空中 6 帧
VIEW = 28                          # 画面里能看到前面多少格
PX = 3                             # 人物在画面里的列
GAMMA, DEATH, EAT = 0.9, 100.0, 10.0


@dataclass
class Thing:
    x: int            # 离人物多少格（世界坐标，跟着滚动减小）
    kind: str         # low / tall / bar / gap / bird / coin
    h: int = 0        # 方块高几格；横杆、飞行物、金币在多高；坑有多宽
    vx: int = 0       # 飞行物比地面多快


@dataclass
class Side:
    speed: int
    things: list
    air: int = -1                     # 在空中第几帧（-1 = 在地上）
    crouch: bool = False
    tick: int = 0
    score: int = 0
    dead: bool = False
    dist: int = 0
    rng: random.Random = field(default_factory=random.Random)
    gen: dict = field(default_factory=dict)   # 往后生成障碍的规则

    def copy(self):
        return Side(self.speed, [Thing(t.x, t.kind, t.h, t.vx) for t in self.things], self.air, self.crouch,
                    self.tick, self.score, self.dead, self.dist, random.Random(self.rng.random()), self.gen)

    @property
    def height(self):
        return 0 if self.air < 0 else ARC[self.air]

    def body(self):
        """人物占的高度：站着 0、1 两格，蹲下只占 0，在空中从当前高度往上两格。"""
        h = self.height
        return {h} if (self.crouch and self.air < 0) else {h, h + 1}


def hits(s: Side, t: Thing) -> bool:
    b = s.body()
    if t.kind == "low":
        return 0 in b
    if t.kind == "tall":
        return bool(b & {0, 1})
    if t.kind in ("bar", "bird"):
        return t.h in b
    return False


def spawn(s: Side):
    """在画面最右边外面接着生成障碍：种类和间距按这一局的规则随机。"""
    g = s.gen
    far = max([t.x + (t.h if t.kind == "gap" else 0) for t in s.things], default=0)
    while far < VIEW + 6:
        far += s.rng.randint(g["gap_min"], g["gap_max"]) * s.speed   # 间距按「帧」算：跑得越快，障碍拉得越开
        kind = s.rng.choices(g["kinds"], g["weights"])[0]
        if kind == "low":
            s.things.append(Thing(far, "low"))
        elif kind == "tall":
            s.things.append(Thing(far, "tall"))
        elif kind == "bar":
            s.things.append(Thing(far, "bar", 1))
        elif kind == "gap":
            w = s.rng.randint(1, g["pit_max"])
            s.things.append(Thing(far, "gap", w))
            far += w
        elif kind == "bird":
            s.things.append(Thing(far, "bird", s.rng.choice([0, 1, 2]), s.rng.choice([0, 1])))
        if s.rng.random() < g["coins"]:
            s.things.append(Thing(far + s.rng.randint(-2, 2), "coin", s.rng.choice([0, 1, 2, 3])))


def step(s: Side, a: str) -> Side:
    """一帧：先动人物（跳 / 蹲），世界往左滚 speed 格，一格一格检查撞没撞上。"""
    if s.dead:
        return s
    if a == "jump" and s.air < 0:
        s.air = 0
    elif s.air >= 0:
        s.air += 1
        if s.air >= len(ARC):
            s.air = -1
    s.crouch = a == "crouch" and s.air < 0
    for _ in range(s.speed):
        for t in s.things:
            t.x -= 1 + (t.vx if t.kind == "bird" else 0)
        s.dist += 1
        for t in list(s.things):
            if t.kind == "coin" and t.x == 0 and t.h in s.body():
                s.score += 1
                s.things.remove(t)
            elif t.kind == "gap" and t.x <= 0 < t.x + t.h and s.height == 0:
                s.dead = True                 # 掉进坑里
            elif t.kind != "gap" and t.kind != "coin" and (t.x == 0 or (t.kind == "bird" and t.vx and t.x == -1)) and hits(s, t):
                s.dead = True
        if s.dead:
            return s
    s.things = [t for t in s.things if t.x + (t.h if t.kind == "gap" else 0) > -2]
    spawn(s)
    s.tick += 1
    return s


def make(mode: str, rng: random.Random) -> Side:
    if mode == "random":
        kinds = rng.sample(["low", "tall", "bar", "gap", "bird"], rng.randint(1, 5))
        gen = {"kinds": kinds, "weights": [rng.random() + 0.2 for _ in kinds], "gap_min": rng.randint(7, 9),
               "gap_max": rng.randint(10, 14), "pit_max": rng.randint(1, 3), "coins": rng.random() * 0.6}
        speed = rng.choice([1, 1, 2])
    elif mode == "dino":       # 考试：方块 + 飞行物，比训练更快
        gen = {"kinds": ["low", "tall", "bird"], "weights": [3, 2, 2], "gap_min": 7, "gap_max": 11, "pit_max": 1, "coins": 0.2}
        speed = 3
    elif mode == "cave":       # 考试：横杆和坑交替
        gen = {"kinds": ["bar", "gap", "low"], "weights": [3, 3, 1], "gap_min": 7, "gap_max": 10, "pit_max": 3, "coins": 0.4}
        speed = 1
    else:
        raise ValueError(mode)
    s = Side(speed, [], rng=rng, gen=gen)
    spawn(s)
    for t in s.things:
        t.x += 6               # 开头留一段空地
    return s


TEST = ["dino", "cave"]


# ---------- teacher: search every timing (all obstacles ahead are on screen) ----------

def search(s: Side, depth: int, leaf):
    """往前搜 depth 帧，每帧在地上时三选一、在空中只能等着；返回每个第一步动作的最好分数。"""
    def go(w: Side, d: int, t: int) -> float:
        if w.dead:
            return -DEATH * GAMMA ** t
        if d == 0:
            return leaf(w) * GAMMA ** t
        best = -math.inf
        acts = ACTS if w.air < 0 else ["none"]
        for a in acts:
            n = w.copy()
            last = n.score
            step(n, a)
            v = EAT * (n.score - last) * GAMMA ** t + go(n, d - 1, t + 1)
            best = max(best, v)
        return best

    out = {}
    for a in ACTS if s.air < 0 else ["none"]:
        n = s.copy()
        last = n.score
        step(n, a)
        out[a] = EAT * (n.score - last) + go(n, depth - 1, 1)
    return out


def teacher(s: Side) -> str:
    sc = search(s, 9, lambda w: 0.0)
    best = max(sc.values())
    return "none" if sc.get("none", -math.inf) >= best - 1e-9 else max(sc, key=sc.get)   # 一样好就别乱跳


# ---------- features + value net ----------

def ahead(s: Side, k: int):
    obs = sorted([t for t in s.things if t.kind != "coin" and t.x + (t.h if t.kind == "gap" else 0) > 0], key=lambda t: t.x)
    return obs[k] if len(obs) > k else None


def state_vec(s: Side):
    if s.dead:
        return None
    v = [1.0, float(s.air >= 0), s.height / 3.0, ((len(ARC) - s.air) / 6.0) if s.air >= 0 else 0.0, float(s.crouch),
         s.speed / 3.0]
    for k in (0, 1):
        t = ahead(s, k)
        if t is None:
            v += [1.0] + [0.0] * 7
            continue
        ticks = max(0, t.x) / max(1, s.speed + (t.vx if t.kind == "bird" else 0))
        v += [min(ticks, 20) / 20.0] + [float(t.kind == x) for x in ("low", "tall", "bar", "gap", "bird")] + \
             [t.h / 3.0, float(ticks <= 2)]
    coins = [t for t in s.things if t.kind == "coin" and t.x > 0]
    c = min(coins, key=lambda t: t.x) if coins else None
    v += [(min(c.x, 20) / 20.0) if c else 1.0, (c.h / 3.0) if c else 0.0]
    return np.array(v, np.float32)


_V = None


def value(s: Side) -> float:
    global _V
    if _V is None:
        _V = np.load(MODELS / "runner_value_net.npz")
    x = state_vec(s)
    if x is None:
        return -DEATH
    return 100.0 * float(np.maximum(0, x @ _V["W1"] + _V["b1"]) @ _V["w2"] + _V["b2"])


def outcome(s: Side, horizon=20) -> float:
    g, last = 0.0, s.score
    for t in range(horizon):
        step(s, teacher(s))
        if s.dead:
            return (g - DEATH * GAMMA ** t) / 100.0
        g += EAT * (s.score - last) * GAMMA ** t
        last = s.score
    return g / 100.0


def gen_job(args):
    seed, n = args
    rng = random.Random(seed)
    out, ep = [], 0
    while len(out) < n:
        s = make("random", random.Random(seed * 7907 + ep))
        ep += 1
        for _ in range(120):
            if rng.random() < 0.4:
                out.append((state_vec(s).tolist(), outcome(s.copy())))
            a = rng.choice(ACTS) if rng.random() < 0.25 else teacher(s)
            step(s, a)
            if s.dead or len(out) >= n:
                break
    return out


def gen(total):
    rows, t = [], time.time()
    with mp.Pool(max(1, mp.cpu_count() - 2)) as pool:
        for part in pool.imap_unordered(gen_job, [(700000 + i, 200) for i in range(total // 200)]):
            rows += part
    X = np.array([r[0] for r in rows], np.float32)
    y = np.array([r[1] for r in rows], np.float32)
    np.savez(HERE / "data" / "runner_value_net.npz", X=X, y=y)
    print(f"写好 {len(y)} 条，{time.time() - t:.0f} 秒；会死的比例 {float((y < -0.3).mean()):.1%}")


def train():
    from . import lookahead as top
    d = np.load(HERE / "data" / "runner_value_net.npz")
    X, y = d["X"], d["y"]
    bad = np.where(y < -0.3)[0]
    rep = max(1, int(0.3 * len(y) / max(1, len(bad))))   # 会死的局面补到大约三成：别让价值网络只会猜平均数
    X = np.concatenate([X] + [X[bad]] * (rep - 1))
    y = np.concatenate([y] + [y[bad]] * (rep - 1))
    print(f"  会死的局面 {len(bad)} 条，各复制 {rep} 份；一共 {len(y)} 条")
    np.savez(HERE / "data" / "value.npz.tmp.npz", X=X, y=y)
    # 跟俯视的价值网络同一套训练代码，只换数据和保存位置
    orig_load = np.load
    np.load = lambda p, *a, **k: orig_load(HERE / "data" / "value.npz.tmp.npz") if str(p).endswith("value.npz") else orig_load(p, *a, **k)
    orig_savez = np.savez
    np.savez = lambda p, **k: orig_savez(HERE / "runner_value_net.npz", **k) if str(p).endswith("value_net.npz") else orig_savez(p, **k)
    try:
        top.train()
    finally:
        np.load, np.savez = orig_load, orig_savez


# ---------- low-level controller ----------

def shield(s: Side, a: str) -> str:
    """安全屏蔽：这一步之后马上撞上，就换一个下一帧不会撞的动作。"""
    def ok(x):
        n = s.copy()
        step(n, x)
        return not n.dead
    if ok(a):
        return a
    for x in ACTS:
        if ok(x):
            return x
    return a


FAST_DEPTH = 6


def fast(s: Side) -> str:
    sc = search(s, FAST_DEPTH, value)
    best = max(sc.values())
    a = "none" if sc.get("none", -math.inf) >= best - 1e-6 else max(sc, key=sc.get)
    return shield(s, a)


def always_none(s: Side) -> str:
    return shield(s, "none")


def play(policy, modes, episodes=30, ticks=300):
    res = {}
    for m in modes:
        deaths = coins = dist = 0
        spent, steps = 0.0, 0
        for ep in range(episodes):
            s = make(m, random.Random(5000 + ep))
            for _ in range(ticks):
                t = time.perf_counter()
                a = policy(s)
                spent += time.perf_counter() - t
                steps += 1
                step(s, a)
                if s.dead:
                    break
            deaths += s.dead
            coins += s.score
            dist += s.dist
        res[m] = (deaths / episodes, coins / episodes, dist / episodes, 1000 * spent / steps)
    return res


def compare():
    modes = TEST + ["random"]
    plain = lambda s: shield(s, (lambda sc: "none" if sc.get("none", -math.inf) >= max(sc.values()) - 1e-6 else max(sc, key=sc.get))(search(s, 10, lambda w: 0.0)))
    res = {"前瞻6帧+价值网络": play(fast, modes), "只前瞻10帧": play(plain, modes), "teacher": play(teacher, modes)}
    print(f"{'横版游戏':10s}" + "".join(f"| {n:^24s}" for n in res))
    print(f"{'':10s}" + "| 死亡率 金币  跑了多远  ms " * len(res))
    for m in modes:
        print(f"{m:10s}" + "".join(f"| {res[n][m][0]:5.0%} {res[n][m][1]:5.1f} {res[n][m][2]:6.0f} {res[n][m][3]:5.2f}" for n in res))


if __name__ == "__main__":
    {"gen": lambda: gen(int(sys.argv[2])), "train": train, "play": compare}[sys.argv[1]]()
