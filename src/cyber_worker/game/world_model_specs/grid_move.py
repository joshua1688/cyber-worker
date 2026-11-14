"""走格子类（grid movement：贪吃蛇、走迷宫、吃豆这一类）的代码世界模型规格。

状态（object-centric，只记角色、不记颜色，换皮不影响）：
  {"w": 宽, "h": 高, "agent": [(x, y), ...]（头在前，后面是身子）, "heading": "up/down/left/right",
   "objects": {角色: [(x, y), ...]}}        角色见 ROLES
坐标交给世界模型时一律是元组（as_tuples），存进经历文件时是 JSON 列表。
动作：{"key": "up" / "down" / "left" / "right"}

核对时只比确定的部分：结束没有；没结束时「我」的位置和朝向、原来就在的东西还在不在。
新冒出来的东西（随机刷新）本来就推不出来，不比；得分由 HUD 异步读出、和格子对不齐，这一版也不比。
"""
import copy
import traceback

from ..paths import KNOW

NAME = "grid_move"
SIGNATURE = "step(state, key) -> (next_state, reward, done)"
ROLES = ("reward", "wall", "hazard", "powerup", "enemy", "neutral", "unknown")
GLYPH = {"reward": "*", "wall": "#", "hazard": "X", "powerup": "P", "enemy": "E", "neutral": "n", "unknown": "?"}
DELTA = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}

# 感知层给的角色 → 规格里的角色。确认过的（亲身经历 / 人工标注）优先，模型的说法其次。
ROLE_FROM_LABEL = {"奖励": "reward", "障碍": "wall", "墙": "wall", "陷阱": "hazard", "危险": "hazard", "敌人": "enemy",
                   "道具": "powerup", "空地": "neutral", "没用的": "neutral"}
ROLE_FROM_FIXED = {"good": "reward", "wall": "wall", "bad": "hazard", "none": "neutral"}


# ---------- 零件库：模型写代码时可以直接用 ----------

def in_bounds(state, x, y):
    """(x, y) 在不在场地里。"""
    return 0 <= x < state["w"] and 0 <= y < state["h"]


def cells(state, role):
    """某种角色占着的格子，集合 {(x, y), ...}。"""
    return {tuple(c) for c in state["objects"].get(role, [])}


def role_at(state, x, y):
    """这一格上是什么角色（没有东西返回 None；「我」不算在内）。"""
    for role, cs in state["objects"].items():
        if [x, y] in cs or (x, y) in cs:
            return role
    return None


def remove_at(state, x, y):
    """把这一格上的东西拿掉（吃掉、打掉）。原地修改。"""
    for role in state["objects"]:
        state["objects"][role] = [c for c in state["objects"][role] if tuple(c) != (x, y)]


def copy_state(state):
    return copy.deepcopy(state)


def as_tuples(state):
    """坐标统一成元组 (x, y)：写代码时 (x, y) in 列表 才比得上。"""
    return {**state, "agent": [tuple(c) for c in state["agent"]],
            "objects": {r: [tuple(c) for c in cs] for r, cs in state["objects"].items()}}


PARTS = {"DELTA": DELTA, "OPPOSITE": OPPOSITE, "in_bounds": in_bounds, "cells": cells, "role_at": role_at,
         "remove_at": remove_at, "copy_state": copy_state}
PARTS_DOC = """可以直接用的（已经导入，不要自己再写）：
- DELTA = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}；OPPOSITE = 反方向
- in_bounds(state, x, y) -> bool：在不在场地里
- cells(state, role) -> {(x, y), ...}：某种角色占着的格子
- role_at(state, x, y) -> 角色或 None：这一格上是什么（「我」不算）
- remove_at(state, x, y)：把这一格上的东西拿掉（原地改）
- copy_state(state) -> 深拷贝"""

WRITE_PROMPT = """你在给一个「走格子」类小游戏写世界模型：一段 Python 函数，照游戏规则推演「按了这个方向键以后，下一格时局面变成什么样」。
画面上的说明文字：{words}
开局你看画面时的判断：{rules}

状态 state 是 dict：
  "w"、"h"：场地宽高（格子数），坐标 (x, y)，x 往右、y 往下，从 0 起
  "agent"：[(x, y), ...]，「我」占的格子，第一个是头，后面按顺序是身子（只有一格就是没有身子）
  "heading"：「我」现在往哪个方向走（"up" / "down" / "left" / "right"）
  "objects"：{{角色: [(x, y), ...]}}，角色有 reward（奖励）、wall（墙）、hazard（危险）、powerup（道具）、enemy（敌人）、neutral（没用的）、unknown（还没认出来的）
动作 key：按的方向键（"up" / "down" / "left" / "right"）。这些角色是程序猜的，可能有错；以下面记下的真实经历为准。

{parts}

下面是真玩时记下的几条（按键之前 → 按键之后；{legend}）：
{examples}

写一个函数。只回代码，放在 ```python 里；代码里不要写注释、不要写推理过程，先在心里想清楚：
def step(state, key):
    ...
    return next_state, reward, done   # next_state 用 copy_state 拷一份再改；reward = 这一步得的分；done = 这一步以后输了就 True
新冒出来的东西（比如吃掉以后在随机位置刷新的奖励）不用推，不加就行。"""

REPAIR_PROMPT = """你写的世界模型：
```python
{code}
```
拿真玩的经历核对，{n} 条里推对了 {ok} 条。下面是推错的几条（按键之前 / 按的键 / 你推出来的 / 实际的；{legend}）：
{fails}
找出哪条规则写错了，改好整段代码。只回代码，放在 ```python 里；代码里不要写注释和推理过程。"""

LEGEND = "H 头，b 身子，" + "，".join(f"{g} {r}" for r, g in GLYPH.items()) + "，. 空"


# ---------- 感知 / 前向模型之间的转换 ----------

def role_of(label=None, fixed=None):
    """感知层对一类东西的判断 → 角色。道具优先认（亲身经历只分得出好坏，分不出道具）。"""
    if ROLE_FROM_LABEL.get(label) == "powerup":
        return "powerup"
    return ROLE_FROM_FIXED.get(fixed) or ROLE_FROM_LABEL.get(label) or "unknown"


def observe(w, h, agent, heading, objs, role):
    """一帧感知结果 → 状态。objs: {(x, y): 类别}；role(类别) -> 角色。"""
    out = {}
    mine = set(map(tuple, agent))
    for c, k in objs.items():
        if tuple(c) not in mine:
            out.setdefault(role(k), []).append([int(c[0]), int(c[1])])
    return {"w": int(w), "h": int(h), "agent": [[int(x), int(y)] for x, y in agent], "heading": heading,
            "objects": {r: sorted(v) for r, v in out.items()}}


def from_world(wd):
    """前向搜索里的 grid_sim.World → 状态（按 World 里已经分好的角色）。"""
    objs = {"wall": sorted(map(list, wd.walls)), "reward": sorted(map(list, wd.goals)), "hazard": sorted(map(list, wd.pits)),
            "enemy": sorted([e.x, e.y] for e in wd.enemies)}
    return as_tuples({"w": wd.w, "h": wd.h, "agent": list(wd.body), "heading": wd.heading,
                      "objects": {r: v for r, v in objs.items() if v}})


# ---------- 核对 ----------

def text(state):
    """状态画成字。"""
    g = [["."] * state["w"] for _ in range(state["h"])]
    for role, cs in state["objects"].items():
        for x, y in cs:
            if 0 <= y < state["h"] and 0 <= x < state["w"]:
                g[y][x] = GLYPH.get(role, "?")
    for i, (x, y) in enumerate(state["agent"]):
        if 0 <= y < state["h"] and 0 <= x < state["w"]:
            g[y][x] = "H" if i == 0 else "b"
    return "\n".join("".join(r) for r in g) + f"\n（朝 {state['heading']}）"


def differences(t, pred, done):
    """推出来的和实际的哪里不一样（空列表 = 推对了）。"""
    if t["done"]:
        return [] if done else ["实际这一步输了，你推的没输"]
    if done:
        return ["实际这一步没输，你推的输了"]
    s, s2, out = t["s"], t["s2"], []
    pa, aa = pred.get("agent") or [], s2["agent"]
    if not pa or tuple(pa[0]) != tuple(aa[0]):
        out.append(f"头的位置：你推的 {tuple(pa[0]) if pa else None}，实际 {tuple(aa[0])}")
    if len(pa) != len(aa) or set(map(tuple, pa)) != set(map(tuple, aa)):
        out.append(f"「我」占的格子：你推的 {len(pa)} 格，实际 {len(aa)} 格")
    if pred.get("heading") != s2["heading"]:
        out.append(f"朝向：你推的 {pred.get('heading')}，实际 {s2['heading']}")
    for role in ROLES:
        before = cells(s, role)
        if before:
            mine, real = cells(pred, role) & before, cells(s2, role) & before
            if mine != real:
                out.append(f"{role}：原来在的 {len(before)} 个里，你推的还剩 {len(mine)} 个，实际剩 {len(real)} 个")
    return out


def predict(step, t):
    try:
        pred, _, done = step(as_tuples(t["s"]), t["a"]["key"])
    except Exception:
        return False, "出错：" + traceback.format_exc(limit=1).strip().splitlines()[-1]
    diff = differences(t, pred or {}, bool(done))
    return (not diff), (pred, done, diff)


def transitions(app):
    from ..replay_buffer import ReplayBuffer
    return ReplayBuffer(app, NAME).load()


def code_path(app):
    return KNOW / f"{app}.{NAME}.world.py"


def _gone(t):
    if t["done"] or not t["s2"]:
        return 0
    return sum(len(cells(t["s"], r) - cells(t["s2"], r)) for r in ROLES)


def _one(t, i=None):
    after = "（这一步以后输了）" if t["done"] else text(t["s2"])
    return f"按键之前：\n{text(t['s'])}\n按了 {t['a']['key']}\n按键之后：\n{after}"


def pick_examples(trans, k=6):
    """挑有代表性的：输了的、吃掉东西的、按了反方向的、身子变长的，再加一条普通的。"""
    picks = []

    def take(pred, n):
        for t in trans:
            if len(picks) >= k:
                return
            if t not in picks and pred(t):
                picks.append(t)
                n -= 1
                if n == 0:
                    return
    take(lambda t: t["done"], 2)
    take(lambda t: _gone(t) > 0, 2)
    take(lambda t: t["a"]["key"] == OPPOSITE.get(t["s"]["heading"]), 1)
    take(lambda t: not t["done"] and t["s2"] and len(t["s2"]["agent"]) > len(t["s"]["agent"]), 1)
    take(lambda t: True, k)
    return "\n\n".join(_one(t) for t in picks)


def fail_text(fails):
    out = []
    for t, got in fails:
        if isinstance(got, str):
            mine, why = got, [got]
        else:
            pred, done, why = got
            mine = "（输了）" if done else text(pred)
        actual = "（这一步以后输了）" if t["done"] else text(t["s2"])
        out.append(f"按键之前：\n{text(t['s'])}\n按了 {t['a']['key']}\n你推出来的：\n{mine}\n实际的：\n{actual}\n不一样的地方：{'；'.join(why)}")
    return "\n\n".join(out)


def _kind(t):
    """这一条属于哪种情况：按的键和朝向的关系、结束没有。对比示例在同一种情况里找。"""
    key, heading = t["a"]["key"], t["s"]["heading"]
    turn = "same" if key == heading else "back" if key == OPPOSITE.get(heading) else "turn"
    return turn, bool(t["done"])


def contrast(wrong, right, k=2):
    """推对了的、和推错的同一种情况、但「我」的长短不一样的几条：差别多半就藏在这里。"""
    picked = []
    for w in wrong:
        same = [t for t in right if _kind(t) == _kind(w) and t not in picked]
        differ = [t for t in same if len(t["s"]["agent"]) != len(w["s"]["agent"])]
        picked += (differ or same)[:1]
        if len(picked) >= k:
            break
    if not picked:
        return ""
    return "\n\n下面几条情况相近、你的代码推对了，和推错的比一比，差在哪：\n" + "\n\n".join(_one(t) for t in picked)


def write_prompt(trans, know):
    return WRITE_PROMPT.format(words=know.get("words") or "（没记下）", rules=know.get("rules") or "（没有）",
                               parts=PARTS_DOC, legend=LEGEND, examples=pick_examples(trans))


def repair_prompt(code, n, ok, fails):
    return REPAIR_PROMPT.format(code=code, n=n, ok=ok, fails=fails, legend=LEGEND)
