"""下落摆放评测基准：固定种子，10 × 20 盘面、7 种标准方块随机出、能看到下一块；比较现有控制器的规划
（genre.search.best：模板 + 共用价值函数，往前看下一块）和通用分层智能体（behavior.ModelAgent，同一个类，
贪吃蛇、跑酷用的也是它，只换模板）。不劣于基线方可替换（回归门槛）。

    python -m cyber_worker.game.eval.falling_bench [局数] [每局最多几块]
"""
import random
import sys
import time

import numpy as np

from ..behavior import ModelAgent
from ..genre.search import best
from ..genre.templates.falling import Falling, State, turns
from ..state import from_falling

W, H = 10, 20
PIECES = {               # 标准七种（I O T S Z J L），格子坐标 + 颜色号
    "I": [(0, 0), (1, 0), (2, 0), (3, 0)], "O": [(0, 0), (1, 0), (0, 1), (1, 1)],
    "T": [(0, 0), (1, 0), (2, 0), (1, 1)], "S": [(1, 0), (2, 0), (0, 1), (1, 1)],
    "Z": [(0, 0), (1, 0), (1, 1), (2, 1)], "J": [(0, 0), (0, 1), (1, 1), (2, 1)],
    "L": [(2, 0), (0, 1), (1, 1), (2, 1)],
}


def piece(rng):
    k = rng.choice(sorted(PIECES))
    c = sorted(PIECES).index(k) + 1
    return turns([(x, y, c) for x, y in PIECES[k]])


def baseline(t):
    return lambda st, score: best(t, st, depth=2)[0]


def model(t):
    agent = ModelAgent(t, depth=2, collect_depth=1, horizon=2)
    return lambda st, score: agent.act(from_falling(st, score))


def play(make_policy, episodes=20, max_pieces=300, seed=0):
    rows = []
    for ep in range(episodes):
        rng = random.Random(seed * 100003 + ep)
        t = Falling()
        policy = make_policy(t)
        board, cur, nxt = np.zeros((H, W), int), piece(rng), piece(rng)
        lines = placed = 0
        dead, spent = False, 0.0
        for _ in range(max_pieces):
            st = State(board, cur, nxt)
            t0 = time.perf_counter()
            a = policy(st, lines)
            spent += time.perf_counter() - t0
            if a is None:
                dead = True
                break
            after, cleared, dead = t.step(st, a)
            placed += 1
            lines += int(cleared) // W
            if dead:
                break
            board, cur, nxt = after.board, nxt, piece(rng)
        rows.append({"lines": lines, "placed": placed, "dead": dead, "ms": 1000 * spent / max(placed, 1)})
    n = len(rows)
    return {"局数": n, "平均消行": round(sum(r["lines"] for r in rows) / n, 1),
            "平均放了几块": round(sum(r["placed"] for r in rows) / n, 1),
            "输了几局": sum(r["dead"] for r in rows), "每块毫秒": round(sum(r["ms"] for r in rows) / n, 1)}


if __name__ == "__main__":
    eps = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    pieces = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    which = sys.argv[3] if len(sys.argv) > 3 else "both"
    if which in ("both", "baseline"):
        print("baseline", play(baseline, eps, pieces))
    if which in ("both", "model"):
        print("model   ", play(model, eps, pieces))
