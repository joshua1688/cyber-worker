"""交换连消（swap match-3）：消消乐、宝石迷阵这一类。

动作 = 相邻两块互换（换完能连成 3 个以上的才算）；前向模型 = 消掉、上面的掉下来、空的随机补、连锁。
补的颜色随机：stochastic = True，搜索取平均（expectimax）。
度量（和别的模板同一套意思）：
  margin   离输多远：还有没有能消的走法（没有就死局）
  mobility 余地：能消的走法有几个（多到 MOB_FULL 个算满）
  reward   这一步一共消掉几块（连锁也算）
"""
import random

import numpy as np

from ..base import Measures

N, COLORS, MOB_FULL = 8, 5, 8


def matches(b):
    m = np.zeros_like(b, bool)
    for y in range(N):
        for x in range(N - 2):
            if b[y, x] >= 0 and b[y, x] == b[y, x + 1] == b[y, x + 2]:
                m[y, x:x + 3] = True
    for x in range(N):
        for y in range(N - 2):
            if b[y, x] >= 0 and b[y, x] == b[y + 1, x] == b[y + 2, x]:
                m[y:y + 3, x] = True
    return m


def settle(b, rng):
    """消掉、掉落、补齐，直到没有能消的；返回 (盘面, 消了几块)。"""
    b, total = b.copy(), 0
    while True:
        m = matches(b)
        n = int(m.sum())
        if not n:
            return b, total
        total += n
        b[m] = -1
        for x in range(N):
            col = [v for v in b[:, x] if v >= 0]
            b[:, x] = [rng.randrange(COLORS) for _ in range(N - len(col))] + col


def swaps(b):
    out = []
    for y in range(N):
        for x in range(N):
            for dy, dx in ((0, 1), (1, 0)):
                y2, x2 = y + dy, x + dx
                if y2 < N and x2 < N and b[y, x] != b[y2, x2]:
                    c = b.copy(); c[y, x], c[y2, x2] = c[y2, x2], c[y, x]
                    if matches(c).any():
                        out.append((y, x, y2, x2))
    return out


def new_board(rng):
    while True:
        b = np.array([[rng.randrange(COLORS) for _ in range(N)] for _ in range(N)])
        b, _ = settle(b, rng)
        if swaps(b):
            return b


class SwapMatch:
    name = "swap_match"
    stochastic = True
    depth = 1         # 每一步动作多（几十种），补块随机：只看一步 + 余地

    def __init__(self, seed=0):
        self.rng = random.Random(seed)

    def actions(self, b):
        return swaps(b)

    def step(self, b, a):
        y, x, y2, x2 = a
        c = b.copy(); c[y, x], c[y2, x2] = c[y2, x2], c[y, x]
        c, n = settle(c, self.rng)
        return c, float(n), False

    def chance(self, b):
        return []

    def measure(self, b, reward=0.0, dead=False) -> Measures:
        k = len(swaps(b))
        if k == 0:
            return Measures(0, 0, 0, reward, True)
        return Measures(margin=1.0, mobility=min(1.0, k / MOB_FULL), reward=reward)
