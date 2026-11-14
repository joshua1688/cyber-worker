"""下落摆放（falling-block placement）：俄罗斯方块、噗哟噗哟这一类。

动作 = 转几下 × 放在哪一列；前向模型 = 直直落到底、满行消掉。
度量（和别的模板同一套意思）：
  margin   最高的块离顶还有几行 / 总行数
  mobility 从顶上能直接伸进去的空格 / 全部空格（被盖住的洞伸不进去，等于空间被困住）
  reward   这一步消了几行
"""
from dataclasses import dataclass

import numpy as np

from ..base import Measures


@dataclass(frozen=True)
class State:
    board: np.ndarray          # H × W，1 = 有块
    piece: tuple | None        # 当前这块的各种转法（每种是格子坐标的元组）
    nxt: tuple | None = None   # 已知的下一块（预览里看到的）


def rotations(cells) -> tuple:
    out, cur = [], list(cells)
    for _ in range(4):
        mx, my = min(x for x, _ in cur), min(y for _, y in cur)
        norm = tuple(sorted((x - mx, y - my) for x, y in cur))
        if norm not in out:
            out.append(norm)
        cur = [(-y, x) for x, y in cur]
    return tuple(out)


def drop(board, shape, x):
    H, W = board.shape
    w = max(a for a, _ in shape) + 1
    if x < 0 or x + w > W:
        return None
    y = -4
    while all(y + b + 1 < H and (y + b + 1 < 0 or not board[y + b + 1, x + a]) for a, b in shape):
        y += 1
    if any(y + b < 0 for _, b in shape):
        return board, 0, True                      # 顶出去了：输
    nb = board.copy()
    for a, b in shape:
        nb[y + b, x + a] = 1
    full = nb.all(1)
    n = int(full.sum())
    if n:
        nb = np.vstack([np.zeros((n, W), np.uint8), nb[~full]])
    return nb, n, False


class Placement:
    name = "placement"

    def actions(self, s: State):
        if s.piece is None:
            return
        W = s.board.shape[1]
        for r, shape in enumerate(s.piece):
            for x in range(W - max(a for a, _ in shape)):
                yield (r, x)

    def step(self, s: State, a):
        res = drop(s.board, s.piece[a[0]], a[1])
        nb, n, dead = res
        return State(nb, s.nxt, None), float(n), dead

    def chance(self, s: State):
        return [s] if s.piece is not None else []

    def measure(self, s: State, reward=0.0, dead=False) -> Measures:
        b = s.board
        H, W = b.shape
        rows = np.nonzero(b.any(1))[0]
        margin = (rows[0] if len(rows) else H) / H     # 一直有一点「别堆太高」的压力（试过余量饱和：堆到快顶才怕，反而更差）
        empty = H * W - int(b.sum())
        reach = int(sum(np.argmax(b[:, x]) if b[:, x].any() else H for x in range(W)))
        mobility = reach / empty if empty else 0.0
        return Measures(margin=margin, mobility=mobility, reward=reward, dead=dead)
