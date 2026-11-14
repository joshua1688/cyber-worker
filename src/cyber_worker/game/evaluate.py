"""Let a policy play every game; report death rate, score, wins and time per move."""
import random
import sys
import time

from . import grid_sim, teacher

TICKS, EPISODES = 200, 30


def random_safe(world, rng):
    return teacher.shield(world, rng.choice(grid_sim.moves(world))), rng.choice(grid_sim.fires(world))


def greedy(world, rng):
    return teacher.greedy_move(world), teacher.best_fire(world)


def teach(world, rng):
    return teacher.decide(world)


def play(policy, game_list, episodes=EPISODES, seed=0):
    rows = {}
    for g in game_list:
        rng = random.Random(seed)
        deaths = score = wins = ticks = 0
        spent = 0.0
        for ep in range(episodes):
            w = grid_sim.make(g, random.Random(seed * 1000 + ep))
            for _ in range(TICKS):
                t = time.perf_counter()
                m, f = policy(w, rng)
                spent += time.perf_counter() - t
                grid_sim.step(w, m, f)
                ticks += 1
                if w.dead or w.won:
                    break
            deaths += w.dead
            score += w.score
            wins += w.won
        rows[g] = (deaths / episodes, score / episodes, wins / episodes, 1000 * spent / max(1, ticks))
    return rows


if __name__ == "__main__":
    pols = {"随便安全": random_safe, "贪心": greedy, "教师模型": teach}
    names = sys.argv[1:] or list(pols)
    allg = grid_sim.TRAIN_GAMES + grid_sim.TEST_GAMES
    res = {n: play(pols[n], allg) for n in names}
    print(f"{'游戏':12s}" + "".join(f"| {n:^22s}" for n in names))
    print(f"{'':12s}" + "| 死亡率  得分  过关  ms   " * len(names))
    for g in allg:
        print(f"{g:12s}" + "".join(f"| {res[n][g][0]:5.0%} {res[n][g][1]:5.1f} {res[n][g][2]:4.0%} {res[n][g][3]:5.1f} " for n in names))
