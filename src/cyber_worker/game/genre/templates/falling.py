"""下落摆放，规则可换（falling-block placement with learned rules）：俄罗斯方块、噗哟噗哟、宝石方块这一类。

规则不写死：开局由模型看画面说，玩的时候用预测对不对来核对、改。规则只用这几项通用的说法：
  clear   怎么消：row = 整行填满；group = 同色相连满 n 个
  n       group 时几个起消
  after   消完以后上面的怎么办：shift = 整行往下挪（俄罗斯方块）；each = 每格各自往下掉
  land    落地时：rigid = 整块停住；each = 每格各自往下掉（噗哟的一对会被拆开）
盘面是整数格子：0 = 空，别的数 = 第几种颜色。块是 ((x, y, 颜色), ...) 的各种转法。
"""
from dataclasses import dataclass, field

import numpy as np

from ..base import Measures

DEFAULT_RULES = {"clear": "row", "n": None, "after": "shift", "land": "rigid"}


@dataclass(frozen=True)
class State:
    board: np.ndarray
    piece: tuple | None
    nxt: tuple | None = None


def turns(cells) -> tuple:
    """一块的各种转法（带颜色）。当前的样子排第一。"""
    out, cur = [], [tuple(c) for c in cells]
    for _ in range(4):
        mx, my = min(x for x, _, _ in cur), min(y for _, y, _ in cur)
        shape = tuple(sorted((x - mx, y - my, c) for x, y, c in cur))
        if shape not in out:
            out.append(shape)
        cur = [(-y, x, c) for x, y, c in cur]
    return tuple(out)


def gravity(b):
    H, W = b.shape
    for x in range(W):
        col = b[:, x][b[:, x] > 0]
        b[:, x] = 0
        if len(col):
            b[H - len(col):, x] = col


def clear_once(b, rules) -> int:
    """消一轮，返回消掉几格（0 = 没消）。row 时顺带把上面的整行挪下来。"""
    H, W = b.shape
    if rules.get("clear") == "group":
        n = int(rules.get("n") or 4)
        seen = np.zeros_like(b, bool)
        gone = 0
        for y in range(H):
            for x in range(W):
                if not b[y, x] or seen[y, x]:
                    continue
                k, grp = b[y, x], [(x, y)]
                seen[y, x] = True
                for gx, gy in grp:
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = gx + dx, gy + dy
                        if 0 <= nx < W and 0 <= ny < H and not seen[ny, nx] and b[ny, nx] == k:
                            seen[ny, nx] = True
                            grp.append((nx, ny))
                if len(grp) >= n:
                    for gx, gy in grp:
                        b[gy, gx] = 0
                    gone += len(grp)
        return gone
    full = (b > 0).all(1)
    k = int(full.sum())
    if k:
        b[:] = np.vstack([np.zeros((k, W), b.dtype), b[~full]])
    return k * W


def place(board, shape, x, rules):
    """把这一块从顶上直直落下放到第 x 列，按规则消。返回（新盘面, 消了几格, 输没输）；放不下返回 None。"""
    H, W = board.shape
    w = max(a for a, _, _ in shape) + 1
    if x < 0 or x + w > W:
        return None
    y = -4
    while all(y + b + 1 < H and (y + b + 1 < 0 or not board[y + b + 1, x + a]) for a, b, _ in shape):
        y += 1
    if any(y + b < 0 for _, b, _ in shape):
        return board, 0, True
    nb = board.copy()
    for a, b, c in shape:
        nb[y + b, x + a] = c
    if rules.get("land") == "each":
        gravity(nb)
    total = 0
    while True:
        gone = clear_once(nb, rules)
        if not gone:
            break
        total += gone
        if rules.get("after") == "each":
            gravity(nb)
        elif rules.get("clear") != "row":
            break                              # 不掉下来就不会连锁
    return nb, total, False


@dataclass
class Falling:
    rules: dict = field(default_factory=lambda: dict(DEFAULT_RULES))
    name: str = "falling"
    idle = None       # 每一块都得放：没有「不动」

    def actions(self, s: State):
        if s.piece is None:
            return
        W = s.board.shape[1]
        for r, shape in enumerate(s.piece):
            for x in range(W - max(a for a, _, _ in shape)):
                yield (r, x)

    def step(self, s: State, a):
        nb, n, dead = place(s.board, s.piece[a[0]], a[1], self.rules)
        return State(nb, s.nxt, None), float(n), dead

    def chance(self, s: State):
        return [s] if s.piece is not None else []

    def measure(self, s: State, reward=0.0, dead=False) -> Measures:
        b = s.board > 0
        H, W = b.shape
        rows = np.nonzero(b.any(1))[0]
        margin = (rows[0] if len(rows) else H) / H
        empty = H * W - int(b.sum())
        reach = int(sum(np.argmax(b[:, x]) if b[:, x].any() else H for x in range(W)))
        mobility = reach / empty if empty else 0.0
        return Measures(margin=margin, mobility=mobility, progress=closeness(s.board, self.rules), reward=reward, dead=dead)


def closeness(board, rules) -> float:
    """离消掉还有多近，从规则推出来（不按游戏写）：整行满 → 各行填了几成；同色够 n 个 → 各组有几成。0~1。"""
    b = board
    if rules.get("clear") == "group":
        n = int(rules.get("n") or 4)
        H, W = b.shape
        seen = np.zeros_like(b, bool)
        total, cells = 0.0, 0
        for y in range(H):
            for x in range(W):
                if not b[y, x] or seen[y, x]:
                    continue
                k, grp = b[y, x], [(x, y)]
                seen[y, x] = True
                for gx, gy in grp:
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = gx + dx, gy + dy
                        if 0 <= nx < W and 0 <= ny < H and not seen[ny, nx] and b[ny, nx] == k:
                            seen[ny, nx] = True
                            grp.append((nx, ny))
                total += len(grp) * min(1.0, len(grp) / n) ** 2
                cells += len(grp)
        return total / cells if cells else 1.0
    filled = (b > 0)
    rows = filled[filled.any(1)]
    return float((rows.mean(1) ** 2).mean()) if len(rows) else 1.0


def candidates():
    """规则能说的所有组合：从经历里挑最能解释的那一套。"""
    for clear, n in [("row", None)] + [("group", k) for k in range(2, 7)]:
        for after in ("shift", "each"):
            for land in ("rigid", "each"):
                yield {"clear": clear, "n": n, "after": after, "land": land}


def explains(rules, replay, same) -> float:
    """这套规则能把记下来的经历推对几成（same 判断两张盘面算不算一样）。"""
    if not replay:
        return 0.0
    ok = 0
    for before, shape, x, after in replay:
        got = place(before, shape, x, rules)
        ok += bool(got) and same(got[0], after)
    return ok / len(replay)


def fit(replay, same, prior=None):
    """世界模型的规则部分：在所有说得出的规则里，挑最能解释经历的；一样好时用模型说的（先验）。"""
    best, best_s = prior or dict(DEFAULT_RULES), explains(prior or DEFAULT_RULES, replay, same)
    for r in candidates():
        sc = explains(r, replay, same)
        if sc > best_s + 1e-9:
            best, best_s = r, sc
    return best, best_s
