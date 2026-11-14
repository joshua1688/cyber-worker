"""滑动合并（slide-merge）：2048、Threes 这一类。

动作 = 上下左右滑（滑了盘面不变的不算）；前向模型 = 全体滑动、相同的合并、空位随机冒 2（九成）或 4。
有随机：stochastic = True，搜索对冒块的结果取平均（expectimax）。
度量（和别的模板同一套意思）：
  margin   离输多远：空格占比（满了又合并不了就输）
  mobility 余地：还能滑动的方向有几个 / 4
  reward   这一步合出来的数加起来
"""
import random

import numpy as np

from ..base import Measures

N = 4


def slide_row(r):
    tiles = [v for v in r if v]
    out, gain, i = [], 0, 0
    while i < len(tiles):
        if i + 1 < len(tiles) and tiles[i] == tiles[i + 1]:
            out.append(tiles[i] * 2); gain += tiles[i] * 2; i += 2
        else:
            out.append(tiles[i]); i += 1
    return out + [0] * (len(r) - len(out)), gain


def slide(b, a):
    """a: up/down/left/right。返回 (新盘面, 合出来的分)。"""
    m = {"left": b, "right": b[:, ::-1], "up": b.T, "down": b.T[:, ::-1]}[a]
    rows, gain = [], 0
    for r in m:
        nr, g = slide_row(list(r)); rows.append(nr); gain += g
    m2 = np.array(rows)
    back = {"left": m2, "right": m2[:, ::-1], "up": m2.T, "down": m2[:, ::-1].T}[a]
    return back, gain


def spawn(b, rng):
    empty = list(zip(*np.nonzero(b == 0)))
    if not empty:
        return b
    b = b.copy(); y, x = rng.choice(empty); b[y, x] = 2 if rng.random() < 0.9 else 4
    return b


def moves(b):
    return [a for a in ("up", "down", "left", "right") if not np.array_equal(slide(b, a)[0], b)]


class SlideMerge:
    name = "slide_merge"
    stochastic = True
    depth = 2
    SAMPLES = 4       # 冒块的结果抽几个取平均

    def __init__(self, seed=0):
        self.rng = random.Random(seed)

    def actions(self, b):
        return moves(b)

    def step(self, b, a):
        nb, gain = slide(b, a)
        return nb, float(gain), False

    def chance(self, b):
        empty = list(zip(*np.nonzero(b == 0)))
        if not empty:
            return []
        picks = self.rng.sample(empty, min(self.SAMPLES, len(empty)))
        out = []
        for y, x in picks:
            nb = b.copy(); nb[y, x] = 2; out.append(nb)
        return out

    def measure(self, b, reward=0.0, dead=False) -> Measures:
        empty = int((b == 0).sum())
        mv = moves(b)
        if not mv and empty == 0:
            return Measures(0, 0, 0, reward, True)
        return Measures(margin=empty / (N * N), mobility=len(mv) / 4, reward=reward)
