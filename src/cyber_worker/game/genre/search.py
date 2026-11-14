"""通用搜索：拿模板给的动作逐个推演，往前多看 depth 层，用同一个价值函数比。"""
from .base import Template
from .value import DEAD, DEFAULT, Weights, value


def scale_of(t):
    """这个游戏平常一步得多少分：推演里见过的非零得分的滑动平均（没见过就是 1）。"""
    return getattr(t, "_scale", 1.0)


def _seen_reward(t, r):
    if r > 0:
        t._scale = 0.98 * getattr(t, "_scale", r) + 0.02 * r


def best(t: Template, state, depth: int = 2, w: Weights = DEFAULT):
    """返回 (最好的动作, 它的分)。没有动作返回 (None, DEAD)。
    公式只有一个；每个大类可以带一组自己的默认权重（模板的 weights），没带就用全局默认。"""
    if w is DEFAULT and getattr(t, "weights", None) is not None:
        w = t.weights
    top, top_v = None, DEAD - 1
    for a in t.actions(state):
        nxt, r, dead = t.step(state, a)
        _seen_reward(t, r)
        v = _value_after(t, nxt, r, dead, depth - 1, w)
        if v > top_v:
            top, top_v = a, v
    return top, top_v


def _value_after(t, state, reward, dead, depth, w):
    here = value(t.measure(state, reward, dead), w, scale_of(t))
    if dead or depth <= 0:
        return here
    futures = list(t.chance(state))
    if not futures:
        return here
    vals = []
    for s in futures:                       # 下一个决策点：自己挑最好的
        _, v = best(t, s, depth, w)
        vals.append(v)
    nxt = sum(vals) / len(vals) if getattr(t, "stochastic", False) else max(vals)   # 有随机（冒新块、抽牌）：取平均（expectimax）
    return nxt * 0.5 + here * 0.5            # 一半看眼前、一半看下一步
