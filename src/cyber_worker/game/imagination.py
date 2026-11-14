"""在脑子里练（learning in imagination）：用从经历里学到的世界模型（规则 + 会掉什么块），推演上百局，调打分权重。

  python imagination.py 练习泡泡下落

世界模型全从这个游戏自己的经历来：规则 = falling.fit 挑出的最能解释经历的那套；块 = 经历里出现过的块和它们的频率。
权重用交叉熵方法（CEM）搜：每组权重在脑子里玩几局，按消掉的格子数 + 撑过的块数打分，留最好的几组，再围着它们搜。
学到的写进 knowledge/<游戏>.json 的 weights，下一局真屏幕上用。
"""
import sys
import time

import numpy as np

from . import falling_controller as pa
from .genre.search import best
from .genre.templates.falling import State, fit, turns
from .genre.value import Weights

POP, ELITE, ROUNDS = 14, 4, 6
EPISODES, PIECES = 4, 120


def pieces_of(replay):
    """经历里掉过哪些块（只看形状和颜色，不管当时转成什么样），各掉了几次。"""
    seen = {}
    for _, shape, _, _ in replay:
        key = min(turns(shape))
        seen[key] = seen.get(key, 0) + 1
    keys = list(seen)
    p = np.array([seen[k] for k in keys], float)
    return keys, p / p.sum()


def imagine(t, keys, p, w, H, W, seed):
    """在世界模型里玩一局：返回（消掉的格子, 撑过的块）。"""
    rng = np.random.default_rng(seed)
    board = np.zeros((H, W), np.int16)
    seq = [turns(keys[i]) for i in rng.choice(len(keys), PIECES + 1, p=p)]
    cleared = 0
    for i in range(PIECES):
        a, _ = best(t, State(board, seq[i], seq[i + 1]), depth=1, w=w)
        if a is None:
            return cleared, i
        nxt, r, dead = t.step(State(board, seq[i]), a)
        board = nxt.board
        cleared += r
        if dead:
            return cleared, i
    return cleared, PIECES


def fitness(t, keys, p, w, H, W):
    res = [imagine(t, keys, p, w, H, W, s) for s in range(EPISODES)]
    return float(np.mean([c + 0.5 * n for c, n in res])), res


def learn(app, log=print):
    """拿这个游戏的经历学出的世界模型，在想象里练打分权重；学到更好的就存进知识。"""
    print = log
    replay = pa.load_replay(app)
    if len(replay) < 20:
        print(f"想象训练：经历太少（{len(replay)} 块），先多玩")
        return
    know = pa.load_know(app)
    rules, sc = fit(replay, pa.same_board, pa.clean_rules(know.get("rules")))
    keys, p = pieces_of(replay)
    H, W = replay[0][0].shape
    t = pa.world_model(app, rules, print)
    print(f"想象训练：规则 {rules}（推对 {sc:.0%}），会掉 {len(keys)} 种块，盘面 {W}×{H}")
    names = ("margin", "mobility", "progress", "reward")
    start = Weights()
    mu = np.array([getattr(start, k) for k in names], float)
    if know.get("weights"):
        mu = np.array([know["weights"].get(k, getattr(start, k)) for k in names], float)
    sd = np.maximum(mu * 0.5, 0.5)
    base, _ = fitness(t, keys, p, Weights(*mu), H, W)
    print(f"现在的权重 {dict(zip(names, mu.round(2)))}：脑子里平均 {base:.1f}")
    rng = np.random.default_rng(1)
    top_w, top_f = mu.copy(), base
    for r in range(ROUNDS):
        t0 = time.time()
        pop = np.clip(rng.normal(mu, sd, (POP, len(names))), 0.0, 20.0)
        scores = [fitness(t, keys, p, Weights(*x), H, W)[0] for x in pop]
        order = np.argsort(scores)[::-1]
        elite = pop[order[:ELITE]]
        mu, sd = elite.mean(0), elite.std(0) + 0.1
        if scores[order[0]] > top_f:
            top_f, top_w = scores[order[0]], pop[order[0]].copy()
        print(f"第 {r + 1} 轮：这一轮最好 {scores[order[0]]:.1f}，到现在最好 {top_f:.1f}（{time.time() - t0:.0f}s）")
    if top_f > base:
        know["weights"] = dict(zip(names, map(float, top_w.round(3))))
        know["learned"] = {"imagined": round(top_f, 1), "was": round(base, 1), "from_pieces": len(replay)}
        pa.save_know(app, know)
        print(f"学到了：{know['weights']}，脑子里从 {base:.1f} 提到 {top_f:.1f}，存下来")
    else:
        print("没找到更好的权重，不改")


if __name__ == "__main__":
    learn(sys.argv[1])
