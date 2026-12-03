"""摸键测验场（benchmark）：几种类型不同的模拟游戏，带标准答案（「我」在哪、每个键干什么）。

用来给认自己 + 摸键打分、比较改前改后，不给任何一个真游戏写规则。尽量照真实情况做：
- 画面是真画出来的图，「东西」由连通区域切出来（和控制器一样），所以会粘连、会碎；
- 截图时间有抖动（记下的时间和画面真正的时刻差几毫秒），帧间隔也不均匀；
- 背景里一直有东西在动（障碍滚进空白处、云、乱走的路人、往下压的敌人）；
- 跑酷撞上障碍就停在结束画面，按空格（或 revive）才重开。

    python -m cyber_worker.game.eval.arcade           # 打分：每种游戏跑几遍，认对「我」的比例、量对键的比例
    python -m cyber_worker.game.eval.arcade 6 --gate  # 关卡：任何一种比 baselines.json 里的「改后」低就失败
"""

from __future__ import annotations

import random
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

W, H = 960, 400
Box = tuple[float, float, float, float]


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += max(0.0, s)


@dataclass
class Sim:
    """所有模拟游戏的共同部分：时钟、按键状态、出画面、切东西。子类只写 step（往前走 dt）和 draw。"""
    seed: int = 0
    clock: Clock = field(default_factory=Clock)
    held: set[str] = field(default_factory=set)
    dead: bool = False

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.sim_t = 0.0  # 游戏里的时刻
        self.shown_t = 0.0  # 最近一张画面记下的时间（带抖动）
        self.img: Any = np.full((H, W), 255, np.uint8)
        self.reset()

    # —— 子类写 ——
    keys: dict[str, str] = field(default_factory=dict)
    truth: dict[tuple[str, str], str] = field(default_factory=dict)  # (键, tap/hold) → 效果种类（move 带方向：move-left …）

    def reset(self) -> None: ...
    def step(self, dt: float) -> None: ...
    def draw(self, img: np.ndarray) -> None: ...
    def me(self) -> Box: raise NotImplementedError

    # —— 给摸键用的接口 ——
    def grab(self) -> tuple[np.ndarray, float]:
        self.clock.t += self.rng.uniform(0.012, 0.024)  # 帧间隔不均匀
        if self.dead:
            return self.img, self.shown_t  # 结束画面：没有新画面
        while self.sim_t < self.clock.t:
            dt = min(0.004, self.clock.t - self.sim_t)
            self.step(dt)
            self.sim_t += dt
            if self.dead:
                break
        img = np.full((H, W), 255, np.uint8)
        self.draw(img)
        self.img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        self.shown_t = self.sim_t + self.rng.gauss(0, 0.004)  # 截图时间抖动
        return self.img, self.shown_t

    def segment(self, f: object) -> list[tuple[Box, object]]:
        """和控制器一样：深色像素膨胀一下连成块，连通区域就是一样东西；横贯画面的、太小的不要。"""
        m: Any = (np.asarray(f)[:, :, 0] < 128).astype(np.uint8)
        line = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((1, W // 4), np.uint8))
        m &= 1 - line  # 抹掉横贯画面的长横线（地面线）：站在上面的东西才分得开
        m = cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=2)
        k, _, st, _ = cv2.connectedComponentsWithStats(m)
        out: list[tuple[Box, object]] = []
        for i in range(1, k):
            x, y, w, h, a = st[i]
            if a < 30 or w > 0.5 * W or h <= 4:
                continue
            out.append(((float(x), float(y), float(w), float(h)), None))
        return out

    def tap(self, k: str) -> None:
        self.held.add(k)
        self.on_down(k)
        self.clock.t += 0.05  # 按一下大约 50 毫秒
        self.held.discard(k)

    def down(self, k: str) -> None:
        self.held.add(k)
        self.on_down(k)

    def up(self, k: str) -> None:
        self.held.discard(k)

    def on_down(self, k: str) -> None: ...

    def revive(self) -> None:
        if self.dead:
            self.dead = False
            self.reset()


def _rect(img: np.ndarray, b: Sequence[float], v: int = 40) -> None:
    x, y, w, h = (int(round(c)) for c in b)
    img[max(0, y):max(0, y + h), max(0, x):max(0, x + w)] = v


@dataclass
class Runner(Sim):
    """横版跑酷：空格起跳、按住 down 变矮；仙人掌从右边滚进来（越来越快），地面虚线和碎石往左滚，云慢慢飘。撞上就结束。"""
    keys: dict[str, str] = field(default_factory=lambda: {"space": "jump", "down": "duck"})
    truth: dict[tuple[str, str], str] = field(default_factory=lambda: {
        ("space", "tap"): "impulse", ("down", "hold"): "shrink", ("w", "tap"): "none", ("w", "hold"): "none",
        ("right", "hold"): "none"})

    def reset(self) -> None:
        self.x = 40.0
        self.jump_at: float | None = None
        self.speed = 300.0
        self.scroll = 0.0
        self.cacti: list[list[float]] = []
        self.next_cactus = self.rng.uniform(0.3, 1.0)
        self.pebbles = [[self.rng.uniform(0, W), self.rng.uniform(306, 318)] for _ in range(25)]
        self.clouds = [[self.rng.uniform(0, W), self.rng.uniform(70, 150)] for _ in range(3)]

    def lift(self) -> float:
        if self.jump_at is None:
            return 0.0
        s = (self.sim_t - self.jump_at) / 0.5
        if s > 1:
            self.jump_at = None
            return 0.0
        return 4 * 100 * s * (1 - s)

    def me(self) -> Box:
        if "down" in self.held and self.jump_at is None:
            return (self.x, 300 - 28, 58, 28)
        return (self.x, 300 - 46 - self.lift(), 44, 46)

    def on_down(self, k: str) -> None:
        if k == "space" and self.jump_at is None:
            self.jump_at = self.sim_t

    def step(self, dt: float) -> None:
        self.speed += 6 * dt
        self.scroll += self.speed * dt
        for c in self.cacti:
            c[0] -= self.speed * dt
        self.cacti = [c for c in self.cacti if c[0] + c[2] > 0]
        self.next_cactus -= dt
        if self.next_cactus <= 0:
            w, h = self.rng.choice([(17, 35), (25, 50), (50, 35), (75, 50)])
            self.cacti.append([W + 5, 300 - h, w, h])
            self.next_cactus = self.rng.uniform(0.9, 2.4)
        for p in self.pebbles:
            p[0] -= self.speed * dt
            if p[0] < 0:
                p[0] += W
        for c in self.clouds:
            c[0] -= 40 * dt
            if c[0] < -50:
                c[0] += W + 50
        mx, my, mw, mh = self.me()
        for c in self.cacti:  # 碰撞框各缩一圈，和真游戏一样宽容一点
            if mx + 6 < c[0] + c[2] - 4 and c[0] + 4 < mx + mw - 6 and my + 6 < c[1] + c[3] and c[1] + 4 < my + mh:
                self.dead = True

    def draw(self, img: np.ndarray) -> None:
        img[300:302, :] = 60  # 地面线
        off = int(self.scroll) % 90
        for gx in range(-off, W, 90):  # 地面上的小坑洼：跟着地面滚
            img[302:304, max(0, gx):max(0, gx + 12)] = 60
        for p in self.pebbles:
            _rect(img, (p[0], p[1], 3, 2), 90)
        for c in self.clouds:
            img[int(c[1]):int(c[1]) + 12, int(c[0]):max(0, int(c[0]) + 44)] = 200  # 浅色：不算深色东西
            img[int(c[1]) + 11:int(c[1]) + 13, max(0, int(c[0])):max(0, int(c[0]) + 44)] = 110
        for c in self.cacti:
            _rect(img, c)
        x, y, w, h = self.me()
        _rect(img, (x, y, w, h - 6))
        leg = int(self.sim_t * 10) % 2  # 跑动的腿：两条腿轮流
        _rect(img, (x + (8 if leg else 22), y + h - 6, 6, 6))


@dataclass
class Walker(Sim):
    """俯视走路：方向键按住往那边走；几个路人随机乱走。没有死亡。"""
    keys: dict[str, str] = field(default_factory=lambda: {"up": "up", "down": "down", "left": "left", "right": "right"})
    truth: dict[tuple[str, str], str] = field(default_factory=lambda: {
        ("left", "hold"): "move-left", ("right", "hold"): "move-right", ("up", "hold"): "move-up",
        ("down", "hold"): "move-down", ("space", "tap"): "none", ("space", "hold"): "none", ("w", "hold"): "none"})

    def reset(self) -> None:
        self.p = [W / 2, H / 2]
        self.npcs = [[self.rng.uniform(50, W - 80), self.rng.uniform(50, H - 80), 0.0, 0.0, 0.0] for _ in range(6)]

    def me(self) -> Box:
        return (self.p[0], self.p[1], 32, 32)

    def step(self, dt: float) -> None:
        v = 150 * dt
        for k, (dx, dy) in {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}.items():
            if k in self.held:
                self.p[0] = min(W - 40, max(8, self.p[0] + dx * v))
                self.p[1] = min(H - 40, max(8, self.p[1] + dy * v))
        for n in self.npcs:
            n[4] -= dt
            if n[4] <= 0:
                a = self.rng.uniform(0, 6.283)
                n[2], n[3], n[4] = 60 * np.cos(a), 60 * np.sin(a), self.rng.uniform(0.3, 1.0)
            n[0] = min(W - 40, max(8, n[0] + n[2] * dt))
            n[1] = min(H - 40, max(8, n[1] + n[3] * dt))

    def draw(self, img: np.ndarray) -> None:
        for n in self.npcs:
            _rect(img, (n[0], n[1], 26, 26), 70)
        _rect(img, self.me())


@dataclass
class Shooter(Sim):
    """射击：按住 left / right 左右移动，空格打出一颗往上飞的子弹（我自己不动）；敌人一排排往下压、左右晃。没有死亡。"""
    keys: dict[str, str] = field(default_factory=lambda: {"left": "left", "right": "right", "space": "fire"})
    truth: dict[tuple[str, str], str] = field(default_factory=lambda: {
        ("left", "hold"): "move-left", ("right", "hold"): "move-right", ("space", "tap"): "none",
        ("up", "hold"): "none", ("w", "tap"): "none"})

    def reset(self) -> None:
        self.x = W / 2
        self.bullets: list[list[float]] = []
        self.enemies = [[100.0 + 110 * i, 40.0 + 50 * j] for i in range(7) for j in range(3)]
        self.phase = 0.0

    def me(self) -> Box:
        return (self.x, 350, 40, 20)

    def on_down(self, k: str) -> None:
        if k == "space":
            self.bullets.append([self.x + 18, 340])

    def step(self, dt: float) -> None:
        if "left" in self.held:
            self.x = max(10, self.x - 200 * dt)
        if "right" in self.held:
            self.x = min(W - 50, self.x + 200 * dt)
        for b in self.bullets:
            b[1] -= 500 * dt
        self.bullets = [b for b in self.bullets if b[1] > 0]
        self.phase += dt
        drift = 30 * np.sin(self.phase * 1.5)
        for i, e in enumerate(self.enemies):
            e[1] += 8 * dt
            e[0] = float(100 + 110 * (i // 3) + drift)
            if e[1] > 300:
                e[1] = 40

    def draw(self, img: np.ndarray) -> None:
        for e in self.enemies:
            _rect(img, (e[0], e[1], 30, 20), 70)
        for b in self.bullets:
            _rect(img, (b[0], b[1], 4, 10))
        _rect(img, self.me())


@dataclass
class Tetris(Sim):
    """俄罗斯方块：我是正在往下掉的那一块（每 0.5 秒落一格）；按住 left / right 每 0.1 秒挪一格，按住 down 加速下落。
    落到底就停住、出新的一块；底下堆着的不动。"""
    keys: dict[str, str] = field(default_factory=lambda: {"left": "left", "right": "right", "down": "drop"})
    truth: dict[tuple[str, str], str] = field(default_factory=lambda: {
        ("left", "hold"): "move-left", ("right", "hold"): "move-right", ("down", "hold"): "move-down",
        ("w", "hold"): "none", ("space", "hold"): "none"})
    CELL = 24

    def reset(self) -> None:
        self.col, self.row, self.fall, self.slide = 8, 0.0, 0.0, 0.0
        self.shape = self.rng.choice([(3, 2), (2, 3), (2, 2), (4, 1)])
        self.pile = [(c, 15) for c in range(4, 16) if self.rng.random() < 0.7]

    def me(self) -> Box:
        w, h = self.shape
        return (200 + self.col * self.CELL, 10 + int(self.row) * self.CELL, w * self.CELL - 2, h * self.CELL - 2)

    def step(self, dt: float) -> None:
        self.slide += dt
        if self.slide >= 0.1:
            self.slide = 0.0
            if "left" in self.held:
                self.col = max(0, self.col - 1)
            if "right" in self.held:
                self.col = min(20 - self.shape[0], self.col + 1)
        self.row += dt * (20 if "down" in self.held else 2)
        if int(self.row) + self.shape[1] >= 15:  # 落到底：停住，换新的一块
            self.pile += [(self.col + i, 14) for i in range(self.shape[0])]
            self.col, self.row = self.rng.randint(4, 12), 0.0
            self.shape = self.rng.choice([(3, 2), (2, 3), (2, 2), (4, 1)])

    def draw(self, img: np.ndarray) -> None:
        for c, r in self.pile:
            _rect(img, (200 + c * self.CELL, 10 + r * self.CELL, self.CELL - 2, self.CELL - 2), 80)
        x, y, w, h = self.me()
        for i in range(self.shape[0]):
            for j in range(self.shape[1]):
                _rect(img, (x + i * self.CELL, y + j * self.CELL, self.CELL - 2, self.CELL - 2))


@dataclass
class Snake(Sim):
    """贪吃蛇：一直往前爬（每 0.12 秒一格），方向键转弯（不能掉头），穿墙从另一边出来；还有几个果子。
    蛇身连成一块，转弯时形状会变。只考认我（键的效果和蛇当时朝哪有关，不打分）。"""
    keys: dict[str, str] = field(default_factory=lambda: {"up": "up", "down": "down", "left": "left", "right": "right"})
    truth: dict[tuple[str, str], str] = field(default_factory=dict)
    CELL = 20

    def reset(self) -> None:
        self.body = [(10 - i, 8) for i in range(6)]
        self.dir, self.tick = (1, 0), 0.0
        self.fruits = [(self.rng.randint(2, 45), self.rng.randint(2, 18)) for _ in range(3)]

    def me(self) -> Box:
        xs = [c for c, _ in self.body]
        ys = [r for _, r in self.body]
        return (min(xs) * self.CELL, min(ys) * self.CELL, (max(xs) - min(xs) + 1) * self.CELL, (max(ys) - min(ys) + 1) * self.CELL)

    def on_down(self, k: str) -> None:
        d = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}.get(k)
        if d and (d[0] != -self.dir[0] or d[1] != -self.dir[1]):
            self.dir = d

    def step(self, dt: float) -> None:
        self.tick += dt
        if self.tick >= 0.12:
            self.tick = 0.0
            c, r = self.body[0]
            head = ((c + self.dir[0]) % 48, (r + self.dir[1]) % 20)
            self.body = [head, *self.body[:-1]]

    def draw(self, img: np.ndarray) -> None:
        for c, r in self.fruits:
            _rect(img, (c * self.CELL + 6, r * self.CELL + 6, 8, 8), 90)
        for c, r in self.body:
            _rect(img, (c * self.CELL, r * self.CELL, self.CELL - 1, self.CELL - 1))


@dataclass
class Platformer(Sim):
    """横版闯关（马里奥那类）：按住 left / right 走，空格起跳；走过画面中间以后镜头跟着我走——
    我在画面上不动了，砖块、敌人、金币整片往反方向移。敌人自己来回走。没有死亡。"""
    keys: dict[str, str] = field(default_factory=lambda: {"left": "left", "right": "right", "space": "jump"})
    truth: dict[tuple[str, str], str] = field(default_factory=lambda: {
        ("space", "tap"): "impulse", ("left", "hold"): "move-left", ("down", "hold"): "none", ("w", "tap"): "none"})

    def reset(self) -> None:
        self.wx, self.cam = 300.0, 0.0
        self.jump_at: float | None = None
        self.bricks = [(self.rng.uniform(0, 4000), self.rng.uniform(150, 230)) for _ in range(40)]
        self.enemies = [[self.rng.uniform(200, 4000), self.rng.choice([-40.0, 40.0])] for _ in range(12)]

    def lift(self) -> float:
        if self.jump_at is None:
            return 0.0
        s = (self.sim_t - self.jump_at) / 0.45
        if s > 1:
            self.jump_at = None
            return 0.0
        return 4 * 80 * s * (1 - s)

    def me(self) -> Box:
        return (self.wx - self.cam, 330 - 32 - self.lift(), 24, 32)

    def on_down(self, k: str) -> None:
        if k == "space" and self.jump_at is None:
            self.jump_at = self.sim_t

    def step(self, dt: float) -> None:
        if "right" in self.held:
            self.wx += 150 * dt
        if "left" in self.held:
            self.wx = max(self.cam + 10, self.wx - 150 * dt)
        self.cam = max(self.cam, self.wx - W / 2)  # 镜头只往右跟
        for e in self.enemies:
            e[0] += e[1] * dt
            if self.rng.random() < dt * 0.5:
                e[1] = -e[1]

    def draw(self, img: np.ndarray) -> None:
        for bx, by in self.bricks:
            _rect(img, (bx - self.cam, by, 30, 30), 90)
        for ex, _ in self.enemies:
            _rect(img, (ex - self.cam, 330 - 24, 24, 24), 70)
        _rect(img, self.me())


GENRES: dict[str, type[Sim]] = {"跑酷": Runner, "俯视走路": Walker, "射击": Shooter, "俄罗斯方块": Tetris,
                                "贪吃蛇": Snake, "横版闯关": Platformer}


def kind_of(e) -> str:
    """量到的效果 → 和标准答案同一种说法（move 带方向）。"""
    if e.kind != "move":
        return e.kind
    vx, vy = e.velocity
    return "move-" + (("right" if vx > 0 else "left") if abs(vx) >= abs(vy) else ("down" if vy > 0 else "up"))


def _iou(a: Box, b: Box) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    return inter / max(a[2] * a[3] + b[2] * b[3] - inter, 1e-9)


@contextmanager
def sim_time(clock: Clock):
    """把真时间换成模拟时钟（time 模块是共用的，换一处就全换了）。"""
    real = time.monotonic, time.sleep
    setattr(time, "monotonic", clock.now)  # noqa: B010 —— 换掉模块里的函数，类型检查不认直接赋值
    setattr(time, "sleep", clock.sleep)  # noqa: B010
    try:
        yield
    finally:
        setattr(time, "monotonic", real[0])  # noqa: B010
        setattr(time, "sleep", real[1])  # noqa: B010


@dataclass
class Score:
    genre: str
    seed: int
    me_ok: bool
    right: int
    total: int
    wrong: list[str]


def play(genre: str, seed: int, make: Callable[[Sim], object]) -> Score:
    """在一种模拟游戏里跑一遍摸键（make(sim) 返回有 find_me / run 的摸键器），对照标准答案打分。"""
    sim = GENRES[genre](seed=seed)
    keys = list(dict.fromkeys(k for k, _ in sim.truth))
    with sim_time(sim.clock):
        disc = make(sim)
        sim.grab()
        found: list[tuple[Box | None, Box]] = []
        real_find = disc.find_me  # type: ignore[attr-defined]

        def find_me(*a, **kw):
            got = real_find(*a, **kw)
            found.append((got[0], sim.me()))
            return got
        disc.find_me = find_me  # type: ignore[attr-defined]
        if keys:
            table = disc.run(keys, hints=list(sim.keys))  # type: ignore[attr-defined]
        else:  # 只考认我的游戏（没有要量的键，run 会直接返回）：单独认一次
            table = {}
            find_me(list(sim.keys), list(sim.keys))
    me_ok = bool(found) and found[0][0] is not None and _iou(found[0][0], found[0][1]) >= 0.3
    right, wrong = 0, []
    for (k, mode), want in sim.truth.items():
        got = table.get(k, {}).get(mode)
        name = kind_of(got) if got is not None else "没量"
        if name == want:
            right += 1
        else:
            wrong.append(f"{k}/{mode}: 该是 {want}，量成 {name}")
    return Score(genre, seed, me_ok, right, len(sim.truth), wrong)


def bench(make: Callable[[Sim], object], seeds: int = 6, verbose: bool = False) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for genre in GENRES:
        scores = [play(genre, s, make) for s in range(seeds)]
        out[genre] = {"认对我": sum(s.me_ok for s in scores) / len(scores),
                      "量对键": sum(s.right for s in scores) / max(1, sum(s.total for s in scores))}
        if verbose:
            for s in scores:
                print(f"  {genre} #{s.seed}: 我{'对' if s.me_ok else '错'}，键 {s.right}/{s.total}", *s.wrong[:3], sep="\n    ")
    return out


def main(argv: list[str]) -> int:
    from cyber_worker.game import affordance as af

    if "--old" in argv:  # 对比用：指定一个改前的模块（有同样接口的 Discovery）
        import importlib.util
        path = argv[argv.index("--old") + 1]
        spec = importlib.util.spec_from_file_location("old_afford", path)
        assert spec is not None and spec.loader is not None
        af = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(af)
        argv = [a for a in argv if a not in ("--old", path)]

    def make(sim: Sim):
        return af.Discovery(sim.grab, sim.segment, sim.tap, sim.down, sim.up, revive=sim.revive)

    nums = [int(a) for a in argv if a.isdigit()]
    res = bench(make, seeds=nums[0] if nums else 6, verbose="-v" in argv)
    for genre, r in res.items():
        keys = f"，量对键 {r['量对键']:.0%}" if GENRES[genre]().truth else ""
        print(f"{genre}：认对我 {r['认对我']:.0%}{keys}")
    if "--gate" in argv:
        from .learning_curve import baselines
        bar = baselines()["摸键测验场-6局"]["改后"]
        worse = [g for g, (me, keys) in bar.items()
                 if res[g]["认对我"] < me - 1e-9 or (keys is not None and res[g]["量对键"] < keys - 1e-9)]
        print("关卡：" + ("不如底线：" + "、".join(worse) if worse else "不比底线差"))
        return 1 if worse else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
