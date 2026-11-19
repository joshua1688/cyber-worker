"""实时走格子（grid movement）：贪吃蛇、吃豆人、过马路、迷宫这一类。

动作 = 上下左右（能停就加停）；前向模型 = grid_sim.step（手写：走一格、身子跟着、敌人按规律走），
或 LearnedGridMove（代码世界模型：模型照这个游戏的经历写、核对过的 step）。
度量（和别的模板同一套意思）：
  margin   离输多远：能追到自己尾巴 / 剩下的空间够不够身子长度，和最近的敌人离多远，取较差的
  mobility 头能走到的空格 / 全部空格
  progress 离最近的奖励多近（1 / (1 + 步数)）
  reward   这一步吃到的分
"""
import os

from ... import grid_sim
from ..base import Measures
from ..value import Weights


def distances(w, start, cap=400):
    """从 start 出发到每个能走到的格子要几步（一次广度优先搜索）。"""
    from collections import deque
    dist, q = {start: 0}, deque([start])
    while q and len(dist) < cap:
        c = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            n = (c[0] + dx, c[1] + dy)
            if n not in dist and (w.free(*n) or n in w.goals):
                dist[n] = dist[c] + 1
                q.append(n)
    return dist


def utility(w):
    """按效用选目标（utility-based target selection）：每个目标 价值 / (1 + 步数)，取最划算的；
    走到之前就会自己消失的目标不算。归一到 0~1（除以最值钱的那个）。"""
    if not w.goals:
        return 0.0
    vals = getattr(w, "goal_vals", {}) or {}
    left = getattr(w, "goal_left", {}) or {}
    dist = distances(w, w.head)
    ok = [c for c in w.goals if dist.get(c) is not None and not (c in left and dist[c] > left[c])]   # 到得了、来得及的
    if not ok:
        return 0.0
    top = max(vals.get(c, 1.0) for c in ok)            # 只拿够得着的目标统一尺度：过期 / 到不了的高价值目标不能把别的压没
    return max(vals.get(c, 1.0) / (1 + dist[c]) for c in ok) / top


def _copy(w):
    """复制局面，连同每个目标的价值和剩余寿命（推演里吃掉 / 过期会改它们）。"""
    x = w.copy()
    x.goal_vals, x.goal_left = dict(getattr(w, "goal_vals", {})), dict(getattr(w, "goal_left", {}))
    return x


def _settle(x, eaten, r):
    """这一步得了分、又有目标被吃掉：得分按那些目标的值记（立刻的分 + 延后的效果）。
    没得分时消失的目标（到时间自己缩回去）不算吃到。最后所有目标的剩余寿命减一。"""
    if eaten and r > 0:
        r = sum(x.goal_vals.pop(g, 1.0) for g in eaten)
    x.goal_left = {c: n - 1 for c, n in x.goal_left.items()}
    return r


CHASERS = {"chase", "homing"}
NEAR_CHASER = 8     # 追兵在这么多步以内才按安全领地算余地


class GridMove:
    name = "grid_move"
    idle = None       # 自动移动：没有「不动」
    # 这一类的默认权重：五个大类一起调参、再完整验证挑出来的（离输远近更重、余地更轻：有追兵时更会躲，别的不退步）
    weights = Weights(margin=5.0, mobility=1.0, progress=1.0, reward=1.5)

    def actions(self, w):
        """能做的动作。蛇不能停、不能掉头（往回走那一步按了也没用，不当成选项）。"""
        back = {"up": "down", "down": "up", "left": "right", "right": "left"}.get(w.heading) if w.snake else None
        return [a for a in grid_sim.moves(w) if not (w.snake and a in ("stay", back))]

    def step(self, w, a):
        x = _copy(w)
        before, goals = x.score, set(x.goals)
        grid_sim.step(x, a, "none")
        return x, _settle(x, goals - set(x.goals), float(x.score - before)), bool(x.dead)

    def chance(self, w):
        return [w]                                    # 实时：下一格又是自己做决定

    def measure(self, w, reward=0.0, dead=False) -> Measures:
        if dead:
            return Measures(0, 0, 0, reward, True)
        free = max(1, w.w * w.h - len(w.walls) - len(w.body))
        space = grid_sim.room(w, w.head, cap=free)
        chasers = [(e.x, e.y) for e in w.enemies if e.kind in CHASERS]   # 只有会追人的才划领地；落物、直线子弹不算
        if chasers and not os.environ.get("NO_VORONOI"):      # 有追兵：余地 = 安全领地（我比所有追兵都先到的格子，Voronoi 区域）
            mine = distances(w, w.head, cap=free)
            theirs = {}
            for c in chasers:
                for cell, d in distances(w, c, cap=free).items():
                    theirs[cell] = min(theirs.get(cell, 99), d)
            terr = sum(1 for cell, d in mine.items() if d < theirs.get(cell, 99))
            mode = os.environ.get("VOR_MODE", "near")      # 默认：追兵 NEAR_CHASER 步以内才按领地算（远处的威胁不影响近处的走法）
            near_c = min((abs(cx - w.head[0]) + abs(cy - w.head[1]) for cx, cy in chasers), default=99)
            if mode == "blend":
                space = 0.5 * space + 0.5 * terr
            elif mode == "near":
                space = terr if near_c <= NEAR_CHASER else space
            else:
                space = terr
        mobility = min(1.0, space / free)
        need = len(w.body) * 2 + 4
        tail_ok = w.snake and len(w.body) > 1 and grid_sim.bfs(w, w.head, [w.body[-1]]) is not None
        trap = 1.0 if tail_ok or not w.snake else min(1.0, space / need)
        near = min((abs(e.x - w.head[0]) + abs(e.y - w.head[1]) for e in w.enemies if e.kind != "shot"), default=99)
        enemy = min(1.0, (near - 1) / 5) if near < 99 else 1.0
        progress = utility(w)
        return Measures(margin=max(0.0, min(trap, enemy)), mobility=mobility, progress=progress, reward=reward)


class LearnedGridMove(GridMove):
    """前向模型换成学出来的代码世界模型（world_model_specs/grid_move 的 step(state, key)）；打分（measure）不变。
    学出来的模型只推「我」和原来就有的东西；敌人怎么动、奖励在哪刷新不推（推不准的部分不假装推得准）。
    代码在某个局面上出错，这一步退回手写的前向模型。"""
    name = "grid_move_learned"

    def __init__(self, step_fn, accuracy=None):
        self._step = step_fn
        self.accuracy = accuracy

    def step(self, w, a):
        from ...world_model_specs.grid_move import from_world
        try:
            s2, r, done = self._step(from_world(w), a)
            r = float(r or 0)
            if not done:
                body = [tuple(c) for c in s2["agent"]]
                rewards = {tuple(c) for c in s2["objects"].get("reward", [])}
                heading = s2["heading"]
        except Exception:
            return super().step(w, a)
        x = _copy(w)
        if done:
            x.dead = True
            return x, r, True
        eaten = {g for g in x.goals if g not in rewards}
        x.body, x.heading = body, heading
        x.goals = [g for g in x.goals if g in rewards]
        r = _settle(x, eaten, max(r, 1.0) if eaten else r)   # 学出来的模型不一定推分数：推出吃掉了就至少算 1 分
        x.score += r
        x.tick += 1
        return x, r, False
