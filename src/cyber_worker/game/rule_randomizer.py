"""每个游戏的规则本身随机：有没有血条、血多少、每种危险掉多少血（有的直接没命）、奖励给多少分（有的每次不一样）、墙是挡路还是撞上没命。
控制器事先不知道这一套，只能边玩边摸。"""
import random

HARMFUL = ["chase", "patrol", "fall", "lane", "turret", "bullet", "invader", "beam", "bomb", "spike", "pit"]


def random_rules(rng: random.Random):
    r = {"hp": rng.choice([0, 0, 3, 5, 8]), "harm": {}, "wall_block": rng.random() < 0.6}
    for k in HARMFUL:
        if rng.random() < 0.3:
            r["harm"][k] = "kill"
        else:
            lo = rng.randint(1, 3)
            r["harm"][k] = (lo, lo + rng.choice([0, 0, 1, 2]))
    lo = rng.randint(1, 5)
    r["goal_val"] = (lo, lo + rng.choice([0, 0, 3, 10]))
    return r


def apply(world, r):
    world.hp, world.harm, world.goal_val, world.wall_block = r["hp"], r["harm"], r["goal_val"], r["wall_block"]
    return world


def describe(r):
    hp = f"血 {r['hp']}" if r["hp"] else "没有血条（碰一下就没命）"
    return f"{hp}；墙{'挡路' if r['wall_block'] else '撞上没命'}；奖励 {r['goal_val'][0]}~{r['goal_val'][1]} 分"
