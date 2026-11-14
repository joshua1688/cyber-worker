"""下落摆放类（falling-block）的代码世界模型规格：状态 = 盘面，动作 = 这一块 + 放第几列。

经历格式（每行一条 JSON）：
  {"s": {"grid": 二维整数表（0 = 空，别的数 = 第几种颜色）}, "a": {"shape": [[dx, dy, 颜色], ...], "x": 第几列},
   "s2": {"grid": ...}, "r": 得分变化或 null, "done": 输没输}
"""
import json
import traceback

import numpy as np

from ..paths import KNOW

NAME = "falling"
SIGNATURE = "step(grid, shape, x) -> (new_grid, reward, done)"


# ---------- 零件库：模型写代码时可以直接用（原来那几类模板拆成的通用零件） ----------

def drop_piece(grid, shape, x):
    """把一块（[[dx, dy, 颜色], ...]）从顶上直直落到第 x 列，整块停在第一次碰到东西的地方。
    返回（放好的新表, 放没放下）。放不下（顶出去了）返回（原表, False）。"""
    H, W = grid.shape
    if x < 0 or x + max(a for a, _, _ in shape) >= W:
        return grid.copy(), False
    y = -4
    while all(y + b + 1 < H and (y + b + 1 < 0 or not grid[y + b + 1, x + a]) for a, b, _ in shape):
        y += 1
    if any(y + b < 0 for _, b, _ in shape):
        return grid.copy(), False
    g = grid.copy()
    for a, b, c in shape:
        g[y + b, x + a] = c
    return g, True


def gravity(grid):
    """每一格各自往下掉，掉到底或碰到东西为止。返回新表。"""
    g = np.zeros_like(grid)
    H, W = grid.shape
    for x in range(W):
        col = grid[:, x][grid[:, x] > 0]
        if len(col):
            g[H - len(col):, x] = col
    return g


def groups(grid):
    """同一种颜色、上下左右连在一起的每一组格子：[(颜色, [(x, y), ...]), ...]。"""
    H, W = grid.shape
    seen = np.zeros(grid.shape, bool)
    out = []
    for y in range(H):
        for x in range(W):
            if not grid[y, x] or seen[y, x]:
                continue
            k, grp = int(grid[y, x]), [(x, y)]
            seen[y, x] = True
            for gx, gy in grp:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = gx + dx, gy + dy
                    if 0 <= nx < W and 0 <= ny < H and not seen[ny, nx] and grid[ny, nx] == k:
                        seen[ny, nx] = True
                        grp.append((nx, ny))
            out.append((k, grp))
    return out


def full_rows(grid):
    """填满的行号列表。"""
    return [y for y in range(grid.shape[0]) if (grid[y] > 0).all()]


def remove_rows(grid, rows):
    """去掉这些行，上面的整行往下挪，顶上补空行。返回新表。"""
    keep = [y for y in range(grid.shape[0]) if y not in set(rows)]
    return np.vstack([np.zeros((len(rows), grid.shape[1]), grid.dtype), grid[keep]])


PARTS = {"np": np, "drop_piece": drop_piece, "gravity": gravity, "groups": groups,
         "full_rows": full_rows, "remove_rows": remove_rows}
PARTS_DOC = """可以直接用的函数（已经导入，不要自己再写）：
- drop_piece(grid, shape, x) -> (新表, 放没放下)：整块从顶上直直落到第 x 列，停在第一次碰到东西的地方
- gravity(grid) -> 新表：每一格各自往下掉
- groups(grid) -> [(颜色, [(x, y), ...]), ...]：同色上下左右相连的每一组
- full_rows(grid) -> [行号]：填满的行
- remove_rows(grid, rows) -> 新表：去掉这些行，上面整行往下挪
- np：numpy"""

WRITE_PROMPT = """你在给一个「下落摆放」类小游戏写世界模型：一段 Python 函数，照游戏规则推演「把这一块放下去以后盘面变成什么样」。
画面上的说明文字：{words}
开局你看画面时说的规则：{rules}

盘面 grid 是 numpy 整数二维表，grid[y][x]，y 从上往下数；0 = 空，别的数 = 第几种颜色（只表示同不同色，号码本身没意义）。
动作：shape 是这一块的格子 [[dx, dy, 颜色], ...]（dx、dy 从 0 起），x 是放在第几列（这块最左边那一格的列号）。

{parts}

下面是真玩时记下的几条（放之前 → 放之后；. 是空，数字是颜色号）：
{examples}

写一个函数。只回代码，放在 ```python 里；代码里不要写注释、不要写推理过程，先在心里想清楚：
def step(grid, shape, x):
    ...
    return new_grid, reward, done   # reward = 这一步消掉了几格；done = 放不下（输了）就 True"""

REPAIR_PROMPT = """你写的世界模型：
```python
{code}
```
拿真玩的经历核对，{n} 条里推对了 {ok} 条。下面是推错的几条（放之前 / 这一块和列号 / 你推出来的 / 实际的）：
{fails}
找出哪条规则写错了，改好整段代码。只回代码，放在 ```python 里；代码里不要写注释和推理过程。"""


def text(g):
    return "\n".join("".join("." if v == 0 else str(int(v) % 10) for v in row) for row in g)


def same(a, b):
    """一样的盘面：有东西的格子一样，同色关系一样（颜色号不必一样）。"""
    a, b = np.asarray(a), np.asarray(b)
    if a.shape != b.shape or ((a > 0) != (b > 0)).any():
        return False
    pairs = {}
    return all(pairs.setdefault(x, y) == y for x, y in zip(a[a > 0].tolist(), b[b > 0].tolist()))


def transitions(app):
    from ..replay_buffer import ReplayBuffer
    return ReplayBuffer(app, NAME).load()


def pick_examples(trans, k=4):
    """挑几条有代表性的给模型看：有东西被消掉的优先（规则藏在那里）。"""
    def gone(t):
        return int((np.array(t["s"]["grid"]) > 0).sum()) + len(t["a"]["shape"]) - int((np.array(t["s2"]["grid"]) > 0).sum())
    ranked = sorted(trans, key=gone, reverse=True)
    chosen = ranked[:k - 1] + [trans[len(trans) // 2]]
    return "\n\n".join(f"放之前：\n{text(t['s']['grid'])}\n这一块 {t['a']['shape']} 放在第 {t['a']['x']} 列\n放之后：\n{text(t['s2']['grid'])}"
                       for t in chosen)


def fail_text(fails):
    out = []
    for t, pred in fails:
        if t in ("compile", "slow"):
            return pred
        got = pred if isinstance(pred, str) else text(pred)
        out.append(f"放之前：\n{text(t['s']['grid'])}\n这一块 {t['a']['shape']} 放在第 {t['a']['x']} 列\n"
                   f"你推出来的：\n{got}\n实际的：\n{text(t['s2']['grid'])}")
    return "\n\n".join(out)


def code_path(app):
    return KNOW / f"{app}.{NAME}.world.py"


def write_prompt(trans, know):
    return WRITE_PROMPT.format(words=know.get("words") or "（没记下）", rules=json.dumps(know.get("rules"), ensure_ascii=False),
                               parts=PARTS_DOC, examples=pick_examples(trans))


def repair_prompt(code, n, ok, fails):
    return REPAIR_PROMPT.format(code=code, n=n, ok=ok, fails=fails)


def predict(step, t):
    """一条经历推得对不对：返回（对没对, 推出来的盘面或出错信息）。"""
    g = np.array(t["s"]["grid"], np.int16)
    try:
        pred = np.asarray(step(g.copy(), [list(c) for c in t["a"]["shape"]], int(t["a"]["x"]))[0])
    except Exception:
        return False, "出错：" + traceback.format_exc(limit=1).strip().splitlines()[-1]
    return same(pred, t["s2"]["grid"]), pred
