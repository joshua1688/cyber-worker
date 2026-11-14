"""Evaluate the small policy network (+ safety shield) play the held-out games; compare with the teacher."""
import numpy as np

from . import evaluate, grid_sim, policy_net, teacher
from .paths import MODELS

W = {q: np.load(MODELS / f"policy_net_{q}.npz") for q in ("move", "fire")}


def choose(q, opts):
    names = list(opts)
    vec = policy_net.move_vec if q == "move" else policy_net.fire_vec
    X = np.array([vec(opts[a], opts) for a in names], np.float32)
    s = np.maximum(0, X @ W[q]["W1"]) @ W[q]["w2"]
    return names[int(np.argmax(s))]


def small(world, rng):
    fx = teacher.facts(world)
    m = choose("move", fx["move"])
    f = choose("fire", fx["fire"]) if "fire" in fx else "none"
    return teacher.shield(world, m), f


if __name__ == "__main__":
    res = {"策略网络": evaluate.play(small, grid_sim.TEST_GAMES), "teacher": evaluate.play(evaluate.teach, grid_sim.TEST_GAMES)}
    print(f"{'没见过的游戏':12s}" + "".join(f"| {n:^24s}" for n in res))
    print(f"{'':12s}" + "| 死亡率  得分  过关  ms    " * len(res))
    for g in grid_sim.TEST_GAMES:
        print(f"{g:12s}" + "".join(f"| {res[n][g][0]:5.0%} {res[n][g][1]:5.1f} {res[n][g][2]:4.0%} {res[n][g][3]:6.2f} " for n in res))
