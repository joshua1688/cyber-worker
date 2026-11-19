"""网格类游戏评测基准（evaluation harness）：固定随机种子在模拟器中批量回合，统计回报、存活步数、停滞、单步决策耗时。
控制器改动须与基线（baseline）对比，不劣于基线方可合入（回归门槛）。

    python -m cyber_worker.game.eval.grid_bench [局数] [每局最多几步]

关卡生成对齐项目自带贪吃蛇：18 × 13，5 段随机短墙，3–4 个陷阱格，初始身长 3、朝右；
目标在任意空格重生（不做可达性约束，含死胡同目标，难度高于游戏本体）。
"""
import random
import sys
import time

from .. import agent, grid_sim

W, H, ROW = 18, 13, 6
STUCK = 300          # 停滞判定：连续无回报步数


def make_board(rng: random.Random) -> grid_sim.World:
    walls = set()
    for _ in range(5):
        x, y, flat, n = 2 + rng.randrange(W - 4), 2 + rng.randrange(H - 4), rng.random() < 0.5, 2 + rng.randrange(3)
        for j in range(n):
            a, b = (x + j, y) if flat else (x, y + j)
            if a < W and b < H and b != ROW:
                walls.add((a, b))
    body = [(4, ROW), (3, ROW), (2, ROW)]
    w = grid_sim.World(W, H, walls, body, [], [], snake=True, heading="right", rng=rng)
    for _ in range(3 + rng.randrange(2)):
        cells = [c for c in w.empty_cells() if c[1] != ROW]
        w.pits.add(rng.choice(cells))
    w.goals.append(rng.choice(w.empty_cells()))
    return w


def shared(w):
    return agent.decide_shared(w.copy(), w.heading, w.heading, late=False)


class Live:
    """与实机决策循环一致（不含大模型调用）：通用搜索 + 停滞处理。"""

    def __init__(self):
        self.gain_at, self.goal_set, self.goal_since, self.t = 0, set(), 0, 0

    def __call__(self, w):
        if set(w.goals) != self.goal_set:
            self.goal_set, self.goal_since = set(w.goals), self.t
        m = shared(w)
        m = agent.commit_if_stalled(w, m, self.t - self.gain_at, self.t - self.goal_since >= agent.COMMIT_AFTER)
        self.t += 1
        return m

    def scored(self):
        self.gain_at = self.t


class Hier:
    """新骨架：目标仲裁 → 选项 → 安全护盾（behavior.HierarchicalAgent）。"""

    def __init__(self):
        from ..behavior import HierarchicalAgent
        self.agent = HierarchicalAgent()

    def __call__(self, w):
        from ..state import from_grid
        return str(self.agent.act(from_grid(w)).value)


class Model:
    """通用分层智能体（behavior.ModelAgent，和跑酷用的是同一个），只换前向模型。"""

    def __init__(self):
        from ..behavior import ModelAgent
        from ..genre.templates.grid_move import GridMove
        self.agent = ModelAgent(GridMove(), depth=3, collect_depth=4, horizon=6)

    def __call__(self, w):
        from ..state import from_grid
        a = self.agent.act(from_grid(w))
        return a or w.heading


def play(policy=shared, episodes=100, max_steps=600, seed=0):
    rows = []
    for ep in range(episodes):
        w = make_board(random.Random(seed * 100003 + ep))
        pol = policy() if isinstance(policy, type) else policy
        last_gain, dry, spent = 0, 0, 0.0
        for t in range(max_steps):
            t0 = time.perf_counter()
            a = pol(w)
            spent += time.perf_counter() - t0
            before = w.score
            grid_sim.step(w, a, "none")
            if w.score > before:
                last_gain = t + 1
                if hasattr(pol, "scored"):
                    pol.scored()
            dry = max(dry, t + 1 - last_gain)
            if w.dead:
                break
        rows.append({"score": w.score, "steps": t + 1, "dead": w.dead, "dry": dry, "ms": 1000 * spent / (t + 1)})
    return rows


def summary(rows):
    n = len(rows)
    return {"局数": n,
            "平均得分": round(sum(r["score"] for r in rows) / n, 2),
            "死了几局": sum(r["dead"] for r in rows),
            "卡住几局": sum(r["dry"] >= STUCK for r in rows),
            "最长没得分": max(r["dry"] for r in rows),
            "每步毫秒": round(sum(r["ms"] for r in rows) / n, 3)}


if __name__ == "__main__":
    eps = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    steps = int(sys.argv[2]) if len(sys.argv) > 2 else 600
    which = sys.argv[3] if len(sys.argv) > 3 else "live"
    pol = {"live": Live, "hier": Hier, "shared": shared, "model": Model}[which]
    print(which, summary(play(policy=pol, episodes=eps, max_steps=steps)))
