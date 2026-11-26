"""游戏代理（game agent）：真实游戏窗口上的外层控制循环。只看画面，不读游戏内部数据。

  开局：模型看画面给出先验（玩法类型、按键、规则、得分在哪）
  → 控制器做主动性检测（按键看谁跟着动，认出「我」）、试键、试玩，结果交回模型确认
  → 每一步：编码器把画面读成物体 → 世界模型推演 → 规划选动作 → 按键 → 经历写进经验回放
  → 世界模型预测和实际对不上、或者长时间没进展：交给模型修（同一招 3 次没用就停下告诉用户）
  → 确认过的知识存进记忆（物体角色：用户 > 亲身经历 > 模型），下一局直接用。

  python agent.py 练习实时贪吃蛇 [局数]
"""
import ast
import json
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from cyber_worker.flow.vision.ocr import Ocr

from . import entity_model, env, grid_sim, hud, llm_label, renderer, reward_spec, view
from .behavior import HierarchicalAgent
from .color_names import color_name
from .entity_model import primary
from .grid_sim import DELTA
from .state import from_grid
from .world_model_specs import grid_move as wm

DIRS = ["up", "down", "left", "right"]
KEYSETS = [{"up": "up", "down": "down", "left": "left", "right": "right"}, {"up": "w", "down": "s", "left": "a", "right": "d"}]


import os

DEBUG = os.environ.get("RP_DEBUG")
from .paths import STATE_DB as USER_DB
from .paths import TMP

ROLE_CN = {"good": "奖励", "bad": "危险", "none": "空地"}


def label_from_experience(k):
    """亲身经历说它是什么：吃了加分 = 奖励；撞了就死 = 危险；走过去被挡住 = 障碍；没事 = 空地。"""
    if k["good"] >= 1 and k["good"] >= k["bad"]:
        return "奖励"
    if k["bad"] >= 1:
        return "敌人" if k.get("moves", 0) >= 2 else "障碍"     # 会动的来伤我 = 危险；不动的（墙）= 障碍，不进去就没事
    if k.get("block", 0) >= 1:
        return "障碍"
    if k["none"] >= 1:
        return "空地"
    return None


STUCK_PROMPT = """这是一个游戏的整个窗口截图。{context}
控制「我」的控制器没有进展：已经走了 {n} 步一分没得，这段时间只走过 {k} 个格子，最近在这些格子里转：{cells}（格子坐标：x 往右、y 往下，从游戏区域左上角数，一格 {cell} 像素）。
它现在的认识：{beliefs}。它看到的目标（奖励）在：{goals}。它算出来{reach}。
你之前对这个情况的判断和让它做的调整：{history}
如果同样的调整已经做过、情况还是一样，说明这个办法没用：换一种；要是试过的办法都没用、看起来是游戏本身走不通，就选 tell_user。
请看整个画面，判断为什么没有进展，再从下面选一种调整告诉它：
- go_goal：直接沿最短的安全路线去吃奖励
- escape：先往远离现在这片的方向走一段，换条路
- relabel：它把东西认错了，在 fix 里改正（role 用这些：{types}）
- restart：这一局已经没救了（比如奖励被围死、自己被困住），按重来键重开
- tell_user：游戏本身走不通或者看不懂，要告诉用户
只回 JSON：{{"why": "一句话原因", "do": "go_goal / escape / relabel / restart / tell_user", "fix": [{{"what": "那种东西", "role": "上面的一种"}}]}}"""


def ask_planner_when_stalled(rgb, context, facts):
    import base64
    import re
    ok, png = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    body = {"model": env.MODEL, "temperature": 0.2, "max_tokens": 400, "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": STUCK_PROMPT.format(context=context, types=llm_label.TYPE_NAMES, **facts)},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png.tobytes()).decode()}}]}]}
    t = time.time()
    out = env.post(env.URL, body, 120)["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", re.sub(r"<think>.*?</think>", "", out, flags=re.S), re.S)
    return (json.loads(m.group(0)) if m else {}), time.time() - t


def escape_loop_move(w, fallback, center):
    """往远离那一圈的方向走：不会死、不困住自己的方向里，挑离圈中心最远的。"""
    from . import lookahead, teacher
    ok = {}
    for a in grid_sim.moves(w):
        if a == "stay" or teacher.real_move(w, a) != a:
            continue
        n = teacher.target_of(w, a)
        if not w.free(*n) or lookahead.rollout(w, a, "none") <= -50 or (w.snake and lookahead.trapped(w, a)):
            continue
        ok[a] = abs(n[0] - center[0]) + abs(n[1] - center[1])
    return max(ok, key=ok.get) if ok else fallback


def decide(est, heading, rules_known, fallback):
    """按键会晚一点到：从「按键生效时我在哪」（照原方向再走一格）来规划；
    挑的方向要保证按键来得及、晚了一格，两种情况都不会死。"""
    def after(w, moves):
        x = w.copy()
        x.respawn_goals = False
        for mv in moves:
            grid_sim.step(x, mv, "none")
            if x.dead:
                break
        return x
    ahead = after(est, [heading])
    base = est if (ahead.dead or not PREDICT) else ahead
    m = go_for_goal(base, fallback) if rules_known else survival_move(base, fallback)

    def ok(a):
        if after(est, [a]).dead:                      # 按键来得及
            return False
        return ahead.dead or not after(est, [heading, a]).dead   # 按键晚了一格
    if ok(m):
        return m
    alts = [a for a in grid_sim.moves(est) if a != "stay" and ok(a)]
    if not alts:
        return m
    return max(alts, key=lambda a: grid_sim.room(after(est, [a]), after(est, [a]).head, cap=300))


PREDICT = os.environ.get("RP_PREDICT") == "1"   # 从下一格出发规划：截图快了、延迟稳定以后再打开
POSITIVE = {"奖励", "道具", "补给", "钥匙", "出口"}
EXPLAIN_FOR = 150   # 自己解释得了的卡住，最多等这么多步；还没进展说明等也没用，照常上报
NOT_YET = ("挡板接球", "滑动合并", "交换消除")   # 已经能认出、但还没有控制器的玩法
ESCALATE = 3     # 同一种调整做了这么多次还是没进展：办法没用，停下告诉用户
SURVIVE_FOR = 120  # 奖励被挡住够不到：先保命这么多步（路一开就提前回去吃），还不行再照常上报


def escalation_reason(history_do, said_why, reach):
    """通用的上报：不看是什么游戏，只看「同一个办法试了几次、有没有进展」。"""
    for do in set(history_do):
        if history_do.count(do) >= ESCALATE:
            return f"同一种办法（{do}）试了 {history_do.count(do)} 次都没进展。模型最后的判断：{said_why}。控制器算的：{reach}"
    return None


def survival_move(w, fallback):
    """只保命：不会死、不困住自己的方向里，挑前面空间最大的；不碰没确认的东西。"""
    from . import lookahead, teacher
    ok = {}
    for a in grid_sim.moves(w):
        if a == "stay" or teacher.real_move(w, a) != a:
            continue
        n = teacher.target_of(w, a)
        if not w.free(*n) or lookahead.rollout(w, a, "none") <= -50 or (w.snake and lookahead.trapped(w, a)):
            continue
        ok[a] = grid_sim.room(w, n, cap=60)
    return max(ok, key=ok.get) if ok else fallback


def shortest_path(w, start, goals, limit=400):
    """最短路线（一串方向），到不了返回 None。"""
    from collections import deque
    goals = set(goals)
    prev, q = {start: None}, deque([start])
    while q:
        c = q.popleft()
        if c in goals:
            out = []
            while prev[c] is not None:
                p, d = prev[c]
                out.append(d)
                c = p
            return out[::-1]
        for d in DIRS:
            n = (c[0] + DELTA[d][0], c[1] + DELTA[d][1])
            if n not in prev and (w.free(*n) or n in goals) and len(prev) < limit:
                prev[n] = (c, d)
                q.append(n)
    return None


def timed_path(w, start, goals, limit=20000):
    """时间扩展图上的广度优先搜索（time-expanded BFS）：蛇身距尾部第 k 节的格子在 k 步后释放（时变障碍）。
    状态 = (格子, 步数, 朝向)；步数超过身长后截断（障碍已全部释放）。禁止反向。
    返回动作序列，不可达返回 None。路径上新生成的身体未计入，调用方需用前向模型校验。"""
    from collections import deque
    goals = set(goals)
    body = list(getattr(w, "body", []) or [])
    n = len(body) + getattr(w, "grow", 0)
    free_at = {c: n - i for i, c in enumerate(body) if i} if getattr(w, "snake", False) else {}
    cap = max(free_at.values(), default=0)
    back = {"up": "down", "down": "up", "left": "right", "right": "left"}

    def open_at(c, t):
        x, y = c
        if not (0 <= x < w.w and 0 <= y < w.h) or c in w.walls or c in getattr(w, "pits", ()):
            return False
        return c in goals or t >= free_at.get(c, 0)
    first = (start, 0, w.heading if getattr(w, "snake", False) else None)
    prev, q = {first: None}, deque([first])
    while q and len(prev) < limit:
        st = q.popleft()
        c, t, h = st
        if c in goals and st != first:
            out = []
            while prev[st] is not None:
                st, d = prev[st]
                out.append(d)
            return out[::-1]
        for d in DIRS:
            if h is not None and d == back[h]:
                continue
            nc = (c[0] + DELTA[d][0], c[1] + DELTA[d][1])
            nt = min(t + 1, cap)
            ns = (nc, nt, d if h is not None else None)
            if ns not in prev and open_at(nc, t + 1):
                prev[ns] = (st, d)
                q.append(ns)
    return None


def has_escape_route(w):
    """这时候还有没有退路：身子会跟着走的，头能走到尾巴就有；不然看剩下的空间够不够自己的大小。"""
    if w.snake and len(w.body) > 1 and grid_sim.bfs(w, w.head, [w.body[-1]]) is not None:
        return True
    return grid_sim.room(w, w.head, cap=len(w.body) * 2 + 4) >= len(w.body) * 2 + 4


def plan_to_goal(w):
    """在脑子里沿最短路线走过去、吃掉（身子跟着变长），到时候还有退路，才去。返回第一步，没有安全的就 None。"""
    route = shortest_path(w, w.head, w.goals) or timed_path(w, w.head, w.goals)
    if not route:
        return None
    sim = w.copy()
    sim.respawn_goals = False
    for d in route:
        grid_sim.step(sim, d, "none")
        if sim.dead:
            return None
    return route[0] if has_escape_route(sim) else None


def keep_escape_route(w, fallback):
    """先不吃：挑走完以后退路最宽的方向（能追着尾巴走的优先，其次剩下的空间大）。"""
    from . import teacher
    best, best_v = None, None
    for a in grid_sim.moves(w):
        if a == "stay" or teacher.real_move(w, a) != a:
            continue
        sim = w.copy()
        sim.respawn_goals = False
        grid_sim.step(sim, a, "none")
        if sim.dead:
            continue
        far = grid_sim.bfs(sim, sim.head, [sim.body[-1]]) if (sim.snake and len(sim.body) > 1) else None
        tail = 1 if far is not None else 0
        # 能追到尾巴的里面挑「离尾巴最远」的：绕远路追尾巴，身子被拉开，自己围出来的死角才会腾出来；
        # 一直挑最近的会在原地小圈打转，身形不变，奖励永远吃不到
        v = (tail, far or 0, grid_sim.room(sim, sim.head, cap=300))
        if best_v is None or v > best_v:
            best, best_v = a, v
    return best or fallback


def go_for_goal(w, fallback, commit=False):
    """目标导向移动：路径可行且到达后仍有逃生路径（escape route）则执行；否则保持逃生路径、延后执行。
    commit：放宽逃生路径约束（局面静止或上层指令要求时）。路径上存活即执行：有限回报优于无限循环的零回报。"""
    if not w.goals:
        return fallback
    first = plan_to_goal(w)
    if first is not None:
        return first
    if commit:
        route = commit_route(w)
        if route:
            return route[0]
    return keep_escape_route(w, fallback)


def _candidate_routes(w):
    """候选路线：最短路、时间扩展最短路，以及先偏一步再走最短路的绕行路线（detour）。"""
    for route in (shortest_path(w, w.head, w.goals), timed_path(w, w.head, w.goals)):
        if route:
            yield route
    for a in DIRS:
        sim = w.copy()
        sim.respawn_goals = False
        grid_sim.step(sim, a, "none")
        if sim.dead or sim.score > w.score:
            continue
        rest = shortest_path(sim, sim.head, sim.goals) or timed_path(sim, sim.head, sim.goals)
        if rest:
            yield [a, *rest]


def _after_reward(w, route):
    """沿路线执行到获得回报为止；途中终止或没拿到回报返回 None。"""
    sim = w.copy()
    sim.respawn_goals = False
    before = sim.score
    for d in route:
        grid_sim.step(sim, d, "none")
        if sim.dead:
            return None
        if sim.score > before:
            return sim
    return None


def survives(w, horizon):
    """按保逃生路径的走法往前推 horizon 步仍不终止（有限视野的存活检查）。"""
    sim = w.copy()
    sim.respawn_goals = False
    for _ in range(horizon):
        a = keep_escape_route(sim, None)
        if a is None:
            return False
        grid_sim.step(sim, a, "none")
        if sim.dead:
            return False
    return True


def commit_route(w):
    """commit 的路线：放宽「到达后有逃生路径」，但不接受拿到回报后立即困死的路线。
    依次取：到达后仍有逃生路径的；到达后还能存活一个身长步数的。都没有返回 None（继续等待）。"""
    if not w.goals:
        return None
    reached = [(r, sim) for r in _candidate_routes(w) if (sim := _after_reward(w, r)) is not None]
    for r, sim in reached:
        if has_escape_route(sim):
            return r
    horizon = len(getattr(w, "body", []) or []) + 2
    for r, sim in reached:
        if survives(sim, horizon):
            return r
    return None


def reaches_alive(w, route):
    """前向模型校验：沿路径执行到获得回报之前不终止。"""
    sim = w.copy()
    sim.respawn_goals = False
    before = sim.score
    for d in route:
        grid_sim.step(sim, d, "none")
        if sim.dead:
            return False
        if sim.score > before:
            return True
    return sim.score > before


COMMIT_AFTER = 150   # 停滞阈值：无回报且目标静止超过该步数，等待不再有期望收益，转为 commit


def commit_if_stalled(est, m, dry, static):
    """停滞处理（stall handling）：无进展且局面静止时，等待策略无收益，改为 commit。"""
    if dry >= COMMIT_AFTER and static and est.goals:
        return go_for_goal(est, m, commit=True)
    return m


POLICY = os.environ.get("RP_POLICY", "shared")
MEASURED = ("number", "text", "advance")   # measure_reward 真正喂了数据的奖励目标类型（count / bar 还没接）
HIER = os.environ.get("RP_HIER", "1") == "1"   # 规则已知的自动移动网格游戏由分层智能体（behavior.HierarchicalAgent）决策；0 = 回退旧决策
# shared：通用搜索 + 共用的手写价值函数（genre/）；value：往前推几步 + 学出来的价值网络（lookahead.py 的 value_net）+ 保命检查；
# old：最早的专用写法
_GRID = None
TRUST_WORLD_MODEL = 0.95     # 学出来的世界模型在经历上一步预测准确率到这么高，才拿来换掉手写的前向模型
LEARN_EVERY = 150           # 经历每多这么多条，局与局之间在后台学 / 修一次世界模型
LOOK_MATCH = 0.1           # 按样子找「我」：差异（0 = 一模一样）小于这个才算找到


def use_world_model(template):
    """换前向模型（forward model）：手写的 GridMove，或拿经历核对过的 LearnedGridMove。"""
    global _GRID
    _GRID = template


SHIELD = os.environ.get("RP_SHIELD", "0") == "1"   # 安全护盾（shielding）：自困动作作为硬约束排除；评测 A/B 未见收益，默认关


def decide_shared(est, heading, fallback, late=False):
    """通用搜索选方向（模板 grid_move + 共用价值函数）。前向模型是 _GRID：默认手写的，世界模型学准了就换成学出来的。
    延迟补偿（latency compensation）按实际延迟来：late = 这一帧画面已经老到按键可能赶不上下一格，
    才要求「晚到一格也不死」；来得及就照实际局面判断（不然冲向墙角吃东西永远算不安全）。"""
    global _GRID
    from . import lookahead
    from .genre.search import best, scale_of
    from .genre.templates.grid_move import GridMove
    from .genre.value import value
    if _GRID is None:
        _GRID = GridMove()
    T = _GRID
    base = est.copy()
    base.respawn_goals = False
    ahead, _, ahead_dead = T.step(base, heading)

    def ok(a):
        _, _, dead = T.step(base, a)
        if dead:
            return False
        if not late or ahead_dead or a == heading:   # 直行不用管按键早晚（结果一样）；只有转弯晚一拍才会先多走一格
            return True
        return not T.step(ahead, a)[2]                 # 按键晚到一格：先照原方向走一格，再转
    scored = []
    for a in T.actions(est):
        if a == "stay":
            continue
        nxt, r, dead = T.step(est, a)
        if dead:
            continue
        _, v_next = best(T, nxt, depth=1)
        v = 0.5 * value(T.measure(nxt, r, dead), T.weights, scale_of(T)) + 0.5 * v_next
        free = not (SHIELD and est.snake and len(est.body) > 3 and lookahead.trapped(est, a))
        scored.append((ok(a), free, v, a))
    if not scored:
        return fallback
    scored.sort(reverse=True)                          # 字典序：延迟安全 > 非自困（护盾）> 价值
    return scored[0][-1]


def cell_color(img, cx, cy, size, skip, bgs):
    """单元格主色（dominant color）：以 (cx, cy) 为中心、边长一格的区域内，排除背景调色板和 skip 后出现最多的颜色。
    与 entity_model.grid 的单元格外观编码一致；单像素采样会落在高光或背景上，导致自身识别失败。"""
    h = max(1, size // 2)
    tile = img[max(0, cy - h):cy + h, max(0, cx - h):cx + h].reshape(-1, 3)
    if not len(tile):
        return None
    vals, n = np.unique(tile, axis=0, return_counts=True)
    for i in np.argsort(-n):
        v = tuple(int(t) for t in vals[i])
        if v == skip or any(sum(abs(a - int(b)) for a, b in zip(v, bg)) < 30 for bg in bgs):
            continue
        return v
    return None


def _moved_along(a, b, ex, ey):
    """两个点之间的位移是不是沿着按键方向、大约一格（8 像素以上，横向几乎不偏）。"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    along, side = (dy * ey, dx) if ey else (dx * ex, dy)
    return along > 8 and abs(side) < 4


def blocked_only_by_body(w, head):
    """到不了奖励，但把自己的身子当空地就到得了：挡路的只是身子，身子会挪开，不是游戏走不通。"""
    if not w.goals or not getattr(w, "body", None):
        return False
    x = w.copy()
    x.body = [head]
    return shortest_path(x, head, x.goals) is not None


def grid_text(w):
    """格子图（world model）画成字：# 墙，* 奖励，! 危险，b 身子，H 头，. 空。"""
    rows = []
    danger = {(e.x, e.y) for e in (getattr(w, "enemies", []) or [])} | set(getattr(w, "pits", []) or [])
    for y in range(w.h):
        row = ""
        for x in range(w.w):
            c = (x, y)
            row += ("H" if c == w.head else "b" if c in w.body else "*" if c in w.goals else
                    "!" if c in danger else "#" if not w.free(x, y) else ".")
        rows.append(row)
    return "\n".join(rows)


def dump_failure_trace(trace, out):
    """早死的局：最后几步的画面 + 程序当时的格子图 + 选的方向，存到 out/。"""
    Path(out).mkdir(parents=True, exist_ok=True)
    t0 = trace[-1][5]
    with open(Path(out) / "steps.txt", "w") as f:
        for i, (img, txt, head, heading, m, t) in enumerate(trace):
            cv2.imwrite(str(Path(out) / f"{i}.png"), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
            f.write(f"== {i}.png  {t - t0:+.2f}s  头{head} 朝{heading} 选{m}\n{txt}\n")


def grid_edges(a0, a1, center, c, limit):
    """一个方向上的格子线：经过 center 那一格的格子线里，离 a0、a1 最近的两条，不超出画面（0 到 limit）。"""
    phase = (center - c / 2) % c                # 格子线的位置除以一格大小的余数
    start = phase + round((a0 - phase) / c) * c
    end = phase + round((a1 - phase) / c) * c
    while start < 0:
        start += c
    while end > limit:
        end -= c
    if end - start < c:                         # 框太小：至少留一格
        end = start + c
    return int(round(start)), int(round(end))


def body_chain(head, cells, prev=()):
    """身子按真实的连接顺序排：从头开始，一格挨一格往下连（上下左右相邻）；有岔路时，
    上一帧排在前面的那一格优先。连不上的格子按上一帧的顺序接在最后。头那格不算身子。"""
    rank = {c: i for i, c in enumerate(prev)}
    left = set(cells) - {head}
    chain, cur = [], head
    while True:
        nxt = [(cur[0] + dx, cur[1] + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
        nxt = [c for c in nxt if c in left]
        if not nxt:
            break
        cur = min(nxt, key=lambda c: rank.get(c, len(rank)))
        chain.append(cur)
        left.discard(cur)
    return chain + sorted(left, key=lambda c: rank.get(c, len(rank)))


class GameAgent:
    def __init__(self, app):
        self.win = env.GameWindow(app)
        self.log = []
        self.score = 0
        self.ocr = Ocr()
        self.ocr.load()
        self._ocr_busy = False

    def say(self, t):
        self.log.append(t)
        print(t, flush=True)

    def hook(self, **kw):
        """给工作室的结构化通知（play.py 换成真的）：每局开始、在等模型。单独跑的时候什么都不做。"""

    def thinking(self, why, on, stop=False):
        """在等模型回答。stop=True：停下来等（开局看懂玩法、一局打完请它看）；否则是后台问，控制器照常玩。
        页面上那一步显示「思考中」，答完换回来。"""
        busy = getattr(self, "_busy", {})
        busy.pop(why, None)
        if on:
            busy[why] = stop
        self._busy = busy
        doing = "思考中" if busy else ""
        if doing != getattr(self, "_doing", ""):
            self._doing = doing
            self.hook(doing=doing)

    def start_capture(self):
        """两路持续画面（ScreenCaptureKit）：游戏区 60 帧/秒给控制器；整个窗口 5 帧/秒，只给认分数和模型用。"""
        self.slow = env.stream(self.win, fps=5)
        self.fast = (env.CroppedFrames(self.slow, self.box) if isinstance(self.slow, env.PolledFrames)    # 后备模式：一路截图两边用
                     else env.stream(self.win, rect=self.box, fps=60))
        self._used_t = 0.0

    def stop_capture(self):
        for s in {id(x): x for x in (getattr(self, "fast", None), getattr(self, "slow", None)) if x}.values():
            if s:
                s.stop()

    def fresh(self):
        """等一张比上次用过的更新的游戏区画面。"""
        b, t = self.fast.newer(self._used_t, timeout=0.2)   # 画面不动时系统不发新帧，别干等
        self._used_t = t
        return b

    LATE = 0.06    # 画面过去这么久（秒）还没按键：可能赶不上下一格（一格约 0.15 秒）

    def prof_add(self, name, t0):
        """每一步各段花了多久（RP_PROF=1 时，一步超过 0.2 秒就把各段时间打出来）。"""
        if not os.environ.get("RP_PROF"):
            return
        p = self.__dict__.setdefault("prof", {})
        p[name] = p.get(name, 0) + time.perf_counter() - t0

    def prof_flush(self, steps):
        p = getattr(self, "prof", None)
        if p and sum(p.values()) > 0.2:
            print(f"  慢的一步（第 {steps} 步）：" + "，".join(f"{k} {v * 1000:.0f}ms" for k, v in p.items()), flush=True)
        self.prof = {}

    def frame_late(self):
        """延迟补偿要不要按「晚到一格」算：看用的这一帧画面已经过去多久。"""
        return getattr(self, "_used_t", 0) and time.monotonic() - self._used_t > self.LATE

    def board(self, rgb=None):
        if rgb is not None:
            x0, y0, x1, y1 = self.box
            return rgb, rgb[y0:y1, x0:x1]
        if getattr(self, "fast", None) is None:
            return self.board(self.win.grab())
        b = self.fresh()
        return self.slow.latest()[0], b

    # ---- 分数：HUD 解析（hud.py）在后台跟着整窗画面跑，只认变了的那一行，不挡控制器 ----
    def start_hud(self):
        self.hud = hud.HudReader(self.ocr, skip_box=self.box)
        r = self.hud.locate(self.slow.latest()[0])
        self.say(f"HUD 解析：找到 {len(self.hud.lines)} 行数字，{self.hud.values}")

        def work():
            seen = 0.0
            changed = getattr(self.slow, "changed", None)            # 工作室分来的画面带「哪几块变了」：按区域订阅
            mark = self.slow.change_mark() if changed else 0
            while not getattr(self, "_hud_stop", False):
                f, t = self.slow.newer(seen, timeout=0.5)
                if t <= seen:
                    continue
                seen = t
                if changed and self.hud.lines and not self.hud.need_locate:
                    mark, hit = changed(mark, [(b[0], b[1], b[2] - b[0], b[3] - b[1]) for b in (ln.box for ln in self.hud.lines)])
                    if not hit:                                    # 分数那几行没变：不用再认
                        self.measure_reward(f)
                        continue
                r = self.hud.update(f)
                sc = self.hud.get("score")
                if sc is not None:
                    self.score = sc
                self.measure_reward(f)
        threading.Thread(target=work, daemon=True).start()

    def pick_view(self, rgb, info):
        """游戏画面在哪：模型给大致的框和镜头类型，程序核对、收紧（view.py）。
        固定镜头：原来按均匀背景找到的棋盘落在模型的框里就照旧用（贪吃蛇这类已经验证过）。"""
        self.camera = view.camera_of(info)
        self.llm_box = view.to_px((info.get("view") or {}).get("area"), rgb.shape)
        note = "模型没给框"
        if self.camera == "fixed":
            if self.llm_box is not None:
                big = view.grow(self.llm_box, rgb.shape, 0.08)
                inside = self.box[0] >= big[0] and self.box[1] >= big[1] and self.box[2] <= big[2] and self.box[3] <= big[3]
                if inside and view.area(self.box) >= 0.3 * view.area(self.llm_box):
                    note = "按背景找到的棋盘就在模型的框里"
                else:
                    self.box, self.bg, note = view.refine_fixed(rgb, self.llm_box, env.play_area)
        elif self.llm_box is not None:
            self.box, note = self.llm_box, "卷轴类：先用模型的框，开始后再按画面在动的地方收紧"
        self.say(f"  游戏画面：镜头 {self.camera}，区域 {self.box}（{note}）")

    def measure_reward(self, rgb=None):
        """HUD 读到的数和字 → 奖励规格量一次。累计的事件奖励就是这一局的「进展」，代替原来的得分往下传。"""
        rw = getattr(self, "reward", None)
        if rw is None:
            return
        nums = {}
        texts = [ln.text for ln in self.hud.lines if getattr(ln, "text", None)]
        for t in texts:
            for label, kind, v in hud.parse(t):
                nums[label] = v
                if kind:
                    nums.setdefault(kind, v)
        nums.update(self.hud.values)
        for g in rw.spec:                                  # 选的是「得分」，HUD 里叫 score：对上
            k = hud.kind_of(g["what"]) if g["kind"] == "number" else None
            if k and k in nums:
                nums.setdefault(g["what"], nums[k])
        travel = width = None
        if rgb is not None and any(g["kind"] == "advance" for g in rw.spec):   # 选了「推进」才算里程（每帧一毫秒左右）
            x0, y0, x1, y1 = self.box
            if not hasattr(self, "odo"):
                self.odo = reward_spec.Odometer()
            travel, width = self.odo.update(rgb[y0:y1, x0:x1]), x1 - x0
        _, _, end = rw.step(reward_spec.Observation(numbers=nums, texts=texts, t=time.time() - self.round_t0,
                                                    travel=travel, width=width or 0))
        if end:
            self.reward_end = end

    @property
    def gain(self):
        """这一局的进展：奖励规格算的累计事件奖励；规格里没有程序量得到的事件目标（只有 count 等没接数据的），
        或者没有规格，就用 HUD 读到的得分——不然进展永远是 0，字幕和停滞判断都会错。"""
        rw = getattr(self, "reward", None)
        if rw is None or not any(g["kind"] in MEASURED for g in rw.spec):
            return self.score
        return rw.progress

    def review_reward(self):
        """每局结束：经历和「什么算好」对不上，就带着证据再问模型一次。"""
        rw = getattr(self, "reward", None)
        why = rw.review() if rw is not None else None
        if not why or getattr(self, "reward_asked", 0) >= 2:
            return
        self.reward_asked = getattr(self, "reward_asked", 0) + 1
        self.say(f"什么算好对不上：{why}。再问模型")
        self.thinking("reward", True, stop=True)
        try:
            rgb = self.win.grab()
            info, _ = env.observe(rgb, extra=f"上次你选的「什么算好」是：{reward_spec.describe(rw.spec)}。"
                                             f"可是玩下来：{why}。请重新选 good。")
        except Exception as e:
            self.say(f"  再问没成：{e}")
            return
        finally:
            self.thinking("reward", False)
        if getattr(self, "info", None) and info.get("good"):
            self.info = dict(self.info, good=info["good"])
            self.keep_rules(rgb, self.info)          # 改过的「什么算好」也记下：下次开局就按改过的
        self.reward = reward_spec.RewardSpec(info.get("good"))
        self.reward.spec = reward_spec.with_scrolling(self.reward.spec, info)
        self.say(f"  改成：{reward_spec.describe(self.reward.spec)}")

    # ---- 开局：模型观察 ----
    def open(self):
        rgb = self.win.grab()
        self.box, self.bg = env.play_area(rgb)
        self.say(f"游戏区域 {self.box}")
        info = self.known_rules(rgb)
        if info:
            goal = info.get("goal")  # 存下的开局观察可能没写目标：不写「目标：None」
            self.say(f"记得这个游戏怎么玩：{info.get('genre')}，目标：{goal}" if goal else "记得这个游戏怎么玩")
        else:
            self.say("开局：请模型看懂玩法")
            self.thinking("open", True, stop=True)
            try:
                info, sec = env.observe(rgb)
            finally:
                self.thinking("open", False)
            self.say(f"模型观察（{sec:.1f} 秒）：{info.get('type')}，玩法={info.get('genre')}，实时={info.get('realtime')}，目标：{info.get('goal')}")
            self.keep_rules(rgb, info)
        self.info = info
        self.reward = reward_spec.RewardSpec(info.get("good"))
        self.reward.spec = reward_spec.with_scrolling(self.reward.spec, info)
        self.round_t0 = time.time()
        self.pick_view(rgb, info)
        self.say(f"  什么算好：{reward_spec.describe(self.reward.spec)}")
        mk = info.get("move_keys") or {}
        self.say(f"  它说移动键：{mk}，其他键：{info.get('other_keys')}")
        self.restart_key = ((info.get("other_keys") or {}).get("重来") or "r").lower()
        cands = ([mk] if all(mk.get(d) for d in DIRS) else []) + KEYSETS
        return cands

    # ---- 开局看懂的玩法（类型、键、目标、什么算得分）：存进这个游戏的记忆，下次不用再等模型 ----
    def rules_file(self):
        from .paths import KNOW
        return KNOW / f"{self.win.app}.observe.json"   # 以游戏名开头：记忆窗口「删除」时一起进回收站

    def known_rules(self, rgb):
        """上次看懂的玩法；窗口大小变了（区域、格子跟着变）或读不出来就当没有。"""
        try:
            got = json.loads(self.rules_file().read_text())
        except (OSError, ValueError):
            return None
        info = got.get("info") or {}
        if got.get("size") != list(rgb.shape[:2]) or not info.get("genre"):
            return None
        return got["info"]

    def keep_rules(self, rgb, info):
        if not info.get("genre"):
            return                                   # 模型没答出来：不存，下次再问
        f = self.rules_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"size": list(rgb.shape[:2]), "info": info}, ensure_ascii=False, indent=1))

    # 这个游戏的纪录（最高分、一局最久、最多连拿、玩过几局）：和玩法存在一起，记忆窗口里那个游戏的「纪录」一组，一样一行
    def kept_best(self):
        """以前存下的最高分（画面上没有「最高」时用）。"""
        try:
            return (json.loads(self.rules_file().read_text()).get("records") or {}).get("best", {}).get("v")
        except (OSError, ValueError, AttributeError):
            return None

    def keep_records(self, **new):
        """new：纪录名 → 这局的值。rounds 是累加，别的取大；破了才换日期。"""
        f = self.rules_file()
        try:
            got = json.loads(f.read_text())
        except (OSError, ValueError):
            return
        recs = got.get("records") or {}
        today = time.strftime("%Y-%m-%d")
        for name, v in new.items():
            old = recs.get(name) or {}
            if name == "rounds":
                recs[name] = {"v": (old.get("v") or 0) + v, "at": today}
            elif v and v > (old.get("v") or 0):
                recs[name] = {"v": v, "at": today}
        f.write_text(json.dumps(got | {"records": recs}, ensure_ascii=False, indent=1))

    def round_highlights(self, score):
        """一局打完的高光时刻：差一点破纪录、连着输。然后把这局算进最高分。"""
        b = self.best_so_far
        if b and 0.8 * b <= score < b:
            self.say(f"高光：差一点破纪录 {score:g}（最高 {b:g}）")
        poor = score <= (0.3 * b if b else 0)
        self.poor_rounds = self.poor_rounds + 1 if poor else 0
        if self.poor_rounds >= 2:
            self.say(f"高光：连着输了 {self.poor_rounds} 局")
        self.best_so_far = max(b or 0, score) or None

    def fix_move_keys(self):
        """按键试出来真正管用的那套键，和记下的玩法不一样（模型看说明看错了，比如说成 WASD，其实只认方向键）：
        记下的改成试出来的，下次开局先试对的，不再白白浪费一局。"""
        keys = dict(getattr(self, "keys", None) or {})
        if not keys or (self.info.get("move_keys") or {}) == keys:
            return
        self.say(f"  移动键其实是 {keys}，记下来，下次先试这套")
        self.info["move_keys"] = keys
        f = self.rules_file()
        try:
            got = json.loads(f.read_text())
        except (OSError, ValueError):
            return
        got.setdefault("info", {})["move_keys"] = keys
        f.write_text(json.dumps(got, ensure_ascii=False, indent=1))

    def forget_rules(self):
        """照存的玩法连自己都认不出：多半记错了，删掉，下次重新看。"""
        self.rules_file().unlink(missing_ok=True)

    def new_front(self, prev, nb):
        """这一帧新占上的那一块（上一帧是背景、这一帧不是）：中心和主色。没有就 None。"""
        pal = getattr(self, "bgs", None) or [self.bg]
        fg = lambda img: np.all([np.abs(img.astype(int) - np.array(b)).sum(2) > 30 for b in pal], axis=0)
        new = (fg(nb) & ~fg(prev)).astype(np.uint8)
        k, lab, st, cen = cv2.connectedComponentsWithStats(new)
        if k <= 1:
            return None
        j = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
        if st[j, cv2.CC_STAT_AREA] < 40:
            return None
        vals, n = np.unique(nb[lab == j], axis=0, return_counts=True)
        return (float(cen[j][0]), float(cen[j][1])), tuple(int(v) for v in vals[n.argmax()])

    def snap_box(self):
        """知道一格多大以后，把游戏区域对齐成整数个格子（右下角为准：左上可能有一条网格线被当成了外面）。"""
        x0, y0, x1, y1 = self.box
        c = self.cell
        at = getattr(self, "me_at", None)
        if at is not None:                          # 按键时亲眼看到的蛇头正好占一格：格子线以它为准，不靠框的边碰巧对上
            h, w = self.slow.latest()[0].shape[:2]
            (bx0, bx1), (by0, by1) = grid_edges(x0, x1, at[0], c, w), grid_edges(y0, y1, at[1], c, h)
            self.box = (bx0, by0, bx1, by1)
            self.say(f"格子对齐：按蛇头（{at[0]:.0f}, {at[1]:.0f}）对齐，区域 {self.box}，一格 {c} 像素")
        else:                                       # 没认出蛇头在哪：照旧从框的右下角往回数
            nx, ny = round((x1 - x0) / c), round((y1 - y0) / c)
            nx -= x1 - nx * c < 0                   # 多算的那一格会伸出画面外（左边成了负数）：少算一格
            ny -= y1 - ny * c < 0
            self.box = (x1 - nx * c, y1 - ny * c, x1, y1)
        self.trim_box()
        self.save_grid_picture()
        self.fast.stop()
        self.fast = (env.CroppedFrames(self.slow, self.box) if isinstance(self.slow, env.PolledFrames)
                     else env.stream(self.win, rect=self.box, fps=60))
        self._used_t = 0.0

    def trim_box(self):
        """对齐到网格线时可能往外多算一行 / 一列（框的边离外面那条线更近），把棋盘外的说明文字、分数栏也算成了格子，
        里面的字被当成东西去认、去碰。最外面一圈几乎看不到棋盘底色的，就是在棋盘外：去掉，每边最多两格。
        棋盘中间本身底色就不多的（背景是图）不动。"""
        rgb = self.slow.latest()[0]
        c, bg = self.cell, np.array(self.bg, dtype=int)
        x0, y0, x1, y1 = self.box
        share = lambda a: float((np.abs(a.astype(int) - bg).sum(-1) < 12).mean()) if a.size else 0.0   # 要卡得紧：棋盘外的深灰和深紫底色只差一点
        if share(rgb[y0 + c:y1 - c, x0 + c:x1 - c]) < 0.5:
            return
        cut = []
        for side in ("top", "bottom", "left", "right"):
            for _ in range(2):
                if (y1 - y0) < 3 * c or (x1 - x0) < 3 * c:
                    break
                strip = {"top": rgb[y0:y0 + c, x0:x1], "bottom": rgb[y1 - c:y1, x0:x1],
                         "left": rgb[y0:y1, x0:x0 + c], "right": rgb[y0:y1, x1 - c:x1]}[side]
                if share(strip) >= 0.2:
                    break
                if side == "top":
                    y0 += c
                elif side == "bottom":
                    y1 -= c
                elif side == "left":
                    x0 += c
                else:
                    x1 -= c
                cut.append(side)
        if cut:
            self.box = (x0, y0, x1, y1)
            self.say(f"格子去掉棋盘外的 {len(cut)} 格（{'、'.join(cut)}），区域 {self.box}")

    def save_grid_picture(self):
        """把这时的整窗画面连同划出来的格子线存成图（和这一次的日志同名，-grid.png）：格子对没对准一眼看得出。"""
        stem = getattr(self, "debug_stem", None)
        if stem is None:
            return
        try:
            img = self.slow.latest()[0][:, :, ::-1].copy()
            x0, y0, x1, y1 = self.box
            for x in range(x0, x1 + 1, self.cell):
                cv2.line(img, (x, y0), (x, y1), (0, 255, 255), 1)
            for y in range(y0, y1 + 1, self.cell):
                cv2.line(img, (x0, y), (x1, y), (0, 255, 255), 1)
            if getattr(self, "me_at", None):
                cv2.circle(img, (int(self.me_at[0]), int(self.me_at[1])), 4, (0, 0, 255), -1)
            cv2.imwrite(f"{stem}-grid.png", img)
        except Exception as e:
            self.say(f"存格子图失败：{e}")

    def remember_look(self, img, at):
        """按键确认「我」的那一帧：以它为中心截一格大小的图，当成「我长什么样」。之后靠样子跟，不靠某一个颜色。"""
        c = max(8, int(getattr(self, "cell", 0) or 0))
        x, y = int(round(at[0])), int(round(at[1]))
        x0, y0 = max(0, x - c // 2), max(0, y - c // 2)
        patch = img[y0:y0 + c, x0:x0 + c]
        self.me_look = patch.copy() if patch.shape[:2] == (c, c) else None

    def locate_me(self, per, b, near=None):
        """用「我长什么样」在画面上找我：有上一帧的位置就只在附近两格里找，四个朝向都试（转弯时样子会转）。
        找到返回所在的格子，样子对不上返回 None。"""
        look = getattr(self, "me_look", None)
        c = per.cell
        if look is None or look.shape[0] != c:
            return None
        x0 = y0 = 0
        area = b
        if near is not None:
            x0, y0 = max(0, (near[0] - 2) * c), max(0, (near[1] - 2) * c)
            area = b[y0:(near[1] + 3) * c, x0:(near[0] + 3) * c]
        if area.shape[0] < c or area.shape[1] < c:
            return None
        best, at = 1.0, None
        for k in range(4):
            t = np.ascontiguousarray(np.rot90(look, k))
            r = cv2.matchTemplate(area, t, cv2.TM_SQDIFF_NORMED)
            v, _, loc, _ = cv2.minMaxLoc(r)
            if v < best:
                best, at = v, loc
        if best > LOOK_MATCH:
            return None
        cx, cy = x0 + at[0] + c / 2, y0 + at[1] + c / 2
        return int(cx // c), int(cy // c)

    def me_cells(self, per, g, b):
        """「我」占着的格子：格子里「我」这个颜色的像素够多就算。「我」常常是头上那块高光，
        它不是格子的主色（主色和身子一样），所以不能只看每格主色。"""
        out = {c for c, v in g.items() if primary(v) == self.me}
        c = per.cell
        H, W = b.shape[0] // c, b.shape[1] // c
        m = np.all(b[:H * c, :W * c] == np.array(self.me, b.dtype), axis=2)
        n = m.reshape(H, c, W, c).sum(axis=(1, 3))
        out |= {(int(x), int(y)) for y, x in zip(*np.nonzero(n >= max(4, 0.02 * c * c)))}
        return out

    def new_look(self, per):
        """新的一局：背景调色板重新认（开局我还短，到处都有的颜色就是背景）；看不到上一局「我」的颜色就重新按键确认。"""
        _, b = self.board()
        self.bgs = per.bgs = env.bg_palette(b)
        self.bg = per.bg = self.bgs[0]
        g, _, _ = per.grid(b)
        # 和认「我」时（blobs）同一个标准：画面上这个颜色的像素够多就是同一套样子。
        # 只看每格主色不行：「我」常常是头上那块高光，主色却是和身子一样的颜色
        if self.locate_me(per, b) is not None or self.me_cells(per, g, b):
            return False
        if os.environ.get("RP_DEBUG"):
            from collections import Counter
            self.say(f"  [调试] 我={self.me} cell={per.cell} 格子里的主色={Counter(primary(v) for v in g.values()).most_common(6)}")
        self.say("这一局换了样子：重新按键确认哪个是我")
        if self.find_agent([self.keys] + [k for k in self.cands if k != self.keys], restart=False):
            per.me = self.me
            per.mine = {tuple(self.body_col)} if getattr(self, "body_col", None) else set()
            per.bgs, per.bg = self.bgs, self.bg     # 就在这一局确认的：背景就是刚才认的
            self.say(f"  认出新的「我」：{color_name(self.me)}" + (f"，身子是{color_name(self.body_col)}" if getattr(self, "body_col", None) else ""))
        return True

    def blobs(self, img):
        """每种颜色（不是底色）只有一块的：位置。"""
        out = {}
        vals, n = np.unique(img.reshape(-1, 3), axis=0, return_counts=True)
        for v, k in zip(vals, n):
            if k < 40 or min(np.abs(v.astype(int) - np.array(b)).sum() for b in (getattr(self, "bgs", None) or [self.bg])) < 30:
                continue
            m = np.all(img == v, axis=2).astype(np.uint8)
            c, _, st, cen = cv2.connectedComponentsWithStats(m)
            if c == 2:
                out[tuple(int(x) for x in v)] = cen[1]
        return out

    def wait_change(self, prev, timeout=1.0):
        t = time.time()
        while time.time() - t < timeout:
            _, b = self.board()
            if b.shape == prev.shape and (b != prev).any():
                return b
            time.sleep(0.01)
        return None

    # ---- 控制器验证按键：按一下，看谁跟着拐 ----
    def find_agent(self, cands, restart=True):
        """按键确认哪个是我。restart=False：不按重开（重开会换皮），就在正在进行的这一局里试。"""
        for keys in (cands + cands if restart else cands):   # 每套键试两遍：重来的那一下有时没跟上
            if restart:
                _, before = self.board()
                self.win.key(self.restart_key)
                self.wait_change(before, 1.0)        # 等画面真换成新的一局再试键：重开没生效就试，会误判「没反应」
            time.sleep(0.15)
            _, fresh = self.board()                # 重开可能换了一套皮：先按新画面认背景，再测按键
            self.bgs = env.bg_palette(fresh)
            self.bg = self.bgs[0]
            for d in ["up", "down", "left", "right"]:
                _, b0 = self.board()
                b1 = self.wait_change(b0, 0.3)
                if b1 is None:
                    b1 = b0                          # 开局停着、等按键才动：直接按键看谁走
                p0, p1 = self.blobs(b0), self.blobs(b1)
                ex, ey = DELTA[d]
                if any(_moved_along(p0[c], p1[c], ex, ey) for c in p1 if c in p0):
                    self.say(f"  [试键] {d}：本来就往这边走，跳过")
                    continue                         # 本来就在往这个方向动：按了也看不出是不是按键起的作用（主动性检测只认「改变了运动」）
                b2 = self.wait_change(b1, 0.3)
                pre1, pre2 = self.new_front(b0, b1), (self.new_front(b1, b2) if b2 is not None else None)
                if pre1 and pre2 and _moved_along(pre1[0], pre2[0], ex, ey):
                    self.say(f"  [试键] {d}：新占的格子本来就往这边走，跳过")
                    continue                         # 同色蛇头的情况：新占上的格子本来就在往这边走
                if b2 is not None:
                    b1, p1 = b2, self.blobs(b2)
                self.win.key(keys[d])
                prev, pprev = b1, p1
                fronts = []
                for _ in range(4):                  # 按键以后看接下来几步，有一步朝按的方向走就算
                    nb = self.wait_change(prev)
                    if nb is None:
                        break
                    pn = self.blobs(nb)
                    for col in pn:
                        if col in pprev and col in p0:
                            dx, dy = pn[col][0] - pprev[col][0], pn[col][1] - pprev[col][1]
                            along, side = (dy * ey, dx) if ey else (dx * ex, dy)
                            if along > 8 and abs(side) < 3:
                                step0 = np.hypot(*(p1[col] - p0[col]))
                                self.keys, self.me = keys, col
                                ox, oy = int(pprev[col][0]), int(pprev[col][1])     # 蛇头刚离开的那一格
                                self.body_col = cell_color(nb, ox, oy, int(round(along)), tuple(col),
                                                           getattr(self, "bgs", None) or [self.bg])
                                self.cell = int(round(along))
                                self.me_at = (self.box[0] + float(pn[col][0]), self.box[1] + float(pn[col][1]))  # 蛇头中心（窗口坐标）：对齐格子用
                                self.remember_look(nb, pn[col])
                                if restart:                         # 第一次才测「不按会不会自己跑」；局中重新确认时已经知道了，不能停下来等
                                    time.sleep(0.2)
                                    _, q0 = self.board()
                                    q1 = self.wait_change(q0, 0.8)          # 不按键，看它自己会不会接着跑
                                    self.auto = step0 > 1 or (q1 is not None and col in self.blobs(q1)
                                                              and np.hypot(*(self.blobs(q1)[col] - self.blobs(q0).get(col, self.blobs(q1)[col]))) > 8)
                                self.say(f"控制器验证：按 {keys[d]} 有反应，认出「我」，一格约 {self.cell} 像素，"
                                         f"{'不按也一直往前跑' if self.auto else '不按就不动'}")
                                return True
                    front = self.new_front(prev, nb)
                    if front and fronts and _moved_along(fronts[-1][0], front[0], ex, ey):
                        col = front[1]                       # 按键以后「新占上的那一块」一直朝按的方向走：那就是我的头（同色的蛇头也认得出）
                        self.keys, self.me = keys, col
                        self.body_col = col
                        self.cell = int(round(abs(front[0][0] - fronts[-1][0][0]) + abs(front[0][1] - fronts[-1][0][1])))
                        self.me_at = (self.box[0] + float(front[0][0]), self.box[1] + float(front[0][1]))
                        self.remember_look(nb, front[0])
                        self.auto = True
                        self.say(f"控制器验证：按 {keys[d]} 有反应，按「新占上的格子往哪走」认出「我」（头和身子同色），一格约 {self.cell} 像素")
                        return True
                    if front:
                        fronts.append(front)
                    prev, pprev = nb, pn
                self.say(f"  [试键] {d}：按 {keys[d]} 以后没看到往这边走（色块 {len(p0)}→{len(pprev)}，"
                         f"新占格子 {[f[0] for f in fronts]}）")
            self.say(f"  按 {keys} 没反应，换一套试")
        return False

    def run(self, rounds=3):
        cands = self.cands = self.open()
        genre = str(self.info.get("genre") or "")
        if "下落" in genre or os.environ.get("RP_GENRE") == "falling":
            self.say(f"玩法：{genre}，交给下落摆放类的控制器")
            return self.run_falling(rounds)
        cam = getattr(self, "camera", "fixed")
        if ("跑酷" in genre or os.environ.get("RP_GENRE") == "runner") and cam == "3d":
            self.told_user = f"这是 3D 的「{genre}」（东西从远处朝我放大过来），我现在只会 2D 横版的，3D 的还不会玩"
            self.say(f"停下不玩了，告诉用户：{self.told_user}")
            return None
        if ("跑酷" in genre and cam in ("scroll_h", "fixed")) or os.environ.get("RP_GENRE") == "runner":
            self.say(f"玩法：{genre}，镜头 {cam}，交给 2D 横版控制器")
            from . import runner_controller
            return runner_controller.RunnerController(self).run(rounds)
        if any(w in genre for w in NOT_YET):          # 认得出是哪一类、但这一类的控制器还没做：照实说，不硬套
            self.told_user = f"这是「{genre}」类的游戏，这一类我还不会玩（控制器还没做）"
            self.say(f"停下不玩了，告诉用户：{self.told_user}")
            return None
        self.start_capture()
        self.start_hud()
        self.best_so_far = max(int(self.hud.get("best") or 0), int(self.kept_best() or 0)) or None   # 以前的最高分：破纪录用
        self.poor_rounds = 0
        if not self.find_agent(cands):
            self.say("没认出怎么操作")
            self.forget_rules()
            return
        self.fix_move_keys()
        self.snap_box()
        per = entity_model.EntityModel()
        per.cell, per.me, per.bg = self.cell, self.me, self.bg
        per.bgs = list(getattr(self, "bgs", None) or [self.bg])
        if getattr(self, "body_col", None):
            per.mine.add(tuple(self.body_col))        # 按键时亲眼看到跟着我走的：是我的身子
        per.real_llm = per.wait_label = True
        per.echo = self.say                     # 模型的判断一回来就打出来
        per.on_ask = lambda on: self.thinking("things", on)   # 后台问新东西：页面显示「思考中」
        self.load(per)
        self.fill_verbs(per)
        per.log = self.log
        per.box = self.box
        i = self.info
        me_txt = f"{color_name(self.me)}的那一块是「我」" + (f"，紧跟在后面的{color_name(self.body_col)}方块是我的身子" if getattr(self, "body_col", None) else "")
        self.say(f"告诉模型（按键亲手确认的）：{me_txt}")
        per.context = (f"控制器已经按方向键亲手确认：{me_txt}，它们不是奖励也不是危险。开局判断要是和这个冲突，以这个为准。\n"
                       f"开局时你看过这个游戏，当时的判断：类型 {i.get('type')}，目标：{i.get('goal')}。"
                       + "".join(f"「{t.get('looks')}」你猜是{t.get('guess')}；" for t in (i.get('things') or [])) + "\n")
        trail_votes = {}
        r, redo = 0, 0
        tot, gain_tot, zero_rounds, results = 0, 0, 0, []
        goal_set, goal_since = set(), 0          # 目标集合及其保持不变的起始步：判断局面是否静止
        stuck_job, stuck_asked, mode, mode_until = None, -999, None, 0
        since_gain = set()
        self.history = []                            # 模型之前的判断和让控制器做的调整
        self.dos = []                                # 上次得分以后让控制器做过的调整
        self.reach = ""
        self.phase = "保命"
        self.start_world_model(self.slow.latest()[0])
        self.say("保命中：规则还没确认，只挑安全、空间大的路走" if not per.labels else f"记忆里有 {len(per.labels)} 条规律，直接按规律行动")
        _, b = self.board()                         # 认出「我」的那一局还没结束：接着玩，不再重开浪费一局
        self.just_restarted = self.locate_me(per, b) is not None and (not self.auto or self.wait_change(b, 0.5) is not None)
        while r < rounds:
            self.hook(start=r + 1)
            per.new_round(self.best_so_far)
            _, before = self.board()
            if not getattr(self, "just_restarted", False):
                self.win.key(self.restart_key)      # 按下重来，控制器马上接手，不干等
            self.just_restarted = False
            self.wait_change(before, 0.3)           # 但要等画面换成新的一局，别照着上一局的结算画面按键
            if self.new_look(per):                  # 每局可能换一套皮：重新认背景，认不出「我」就重新按键确认
                trail_votes = {}                    # 换了样子：「我的身子是什么颜色」的票数清零重投，头的记录也清掉
                self._mine_cells = set()
            per.new_episode()
            self.hier = HierarchicalAgent()          # 每回合重置目标仲裁与停滞计数
            self.hud.new_episode()
            if getattr(self, "reward", None) is not None:
                self.reward.new_round()
            self.round_t0, self.reward_end = time.time(), None
            if hasattr(self, "odo"):
                self.odo.reset()                              # 里程每局从零算
            kicked = False
            self.score, last_head, last_move_t, heading = 0, None, time.time(), "right"
            order, steps = [], 0
            wm_s, wm_a, wm_score, quit_round = None, None, 0, False   # 世界模型的经历：上一格的状态、按的键、当时的分
            trail_heads, last_score, last_len = [], 0, 0
            found_by = {"样子": 0, "颜色": 0, "没找到": 0}        # 这一局每一帧是靠什么找到「我」的
            while True:
                rgb, b = self.board()
                _t0 = time.perf_counter()
                g, W, H = per.grid(b)
                self.prof_add('grid', _t0)
                seen = self.locate_me(per, b, last_head)          # 先按样子在上一帧位置附近找
                heads = [seen] if seen is not None else sorted(self.me_cells(per, g, b))
                found_by["样子" if seen is not None else ("颜色" if heads else "没找到")] += 1
                if seen is not None and DEBUG:
                    by_col = self.me_cells(per, g, b)
                    if by_col and seen not in by_col:
                        found_by["对不上"] = found_by.get("对不上", 0) + 1
                if len(heads) > 1:                     # 头和身子同色：新占上的那一格才是头（上一帧还没被我占着）
                    fresh = [c for c in heads if c not in getattr(self, "_mine_cells", set())]
                    self._mine_cells = set(heads)
                    heads = fresh[:1] if fresh else ([last_head] if last_head in heads else heads[:1])
                else:
                    self._mine_cells = set(heads)
                if not heads:
                    if time.time() - last_move_t > 1.0:
                        break
                    continue
                head = heads[0]
                if steps == 0 and not kicked and time.time() - last_move_t > 0.3:
                    self.win.key(self.keys[heading])       # 开局停着等按键：马上按，让它跑起来
                    kicked = True
                if head == last_head:
                    if time.time() - last_move_t > 1.0:    # 一秒不动：这局结束了
                        break
                    time.sleep(0.005)
                    continue
                if last_head is not None:
                    d = (head[0] - last_head[0], head[1] - last_head[1])
                    heading = next((k for k in DIRS if DELTA[k] == d), heading)
                    # 跟着我走的东西：我刚离开的格子，这一帧被它占了
                    v = g.get(last_head)
                    if v is not None:
                        trail_votes[v] = trail_votes.get(v, 0) + 1
                if DEBUG and last_head is not None:
                    self.ticks = (getattr(self, "ticks", []) + [time.time() - last_move_t])[-200:]
                if last_head is not None and 0.03 < time.time() - last_move_t < 1.0:   # 实际走一格多少秒：换算时变危险的节奏
                    per.tick_s = 0.8 * per.tick_s + 0.2 * (time.time() - last_move_t)
                prev_head = last_head                   # 上一帧的头：这一帧紧挨着头的那节身子
                last_move_t, last_head = time.time(), head
                t_seen = time.time()
                steps += 1
                tot += 1
                trail = max(trail_votes, key=trail_votes.get) if trail_votes and max(trail_votes.values()) >= 3 else None
                if trail is None and getattr(self, "body_col", None):
                    trail = tuple(self.body_col)                 # 开局按键时已经亲眼看到身子的颜色：第一步就用，不等投票
                img = b.copy()
                body = []
                if trail is not None:
                    tcells = {c for c, v in g.items() if v == trail}
                    order = body_chain(head, tcells, ([prev_head] if prev_head is not None else []) + order)
                    body = order
                    m = np.all(img == np.array(primary(trail)), axis=2)
                    img[m] = self.bg                        # 自己的身子不当成外面的东西
                per.full = rgb
                _t0 = time.perf_counter()
                self.snap(per, g, b)
                self.prof_add('snap', _t0)
                _t0 = time.perf_counter()
                self.sync(per)
                self.prof_add('sync', _t0)
                _t0 = time.perf_counter()
                est = per.perceive(img)
                self.prof_add('perceive', _t0)
                if est is None:
                    continue
                if self.auto:
                    est.snake, est.heading = True, heading
                    est.body = [head] + body
                _t0 = time.perf_counter()
                m, f = per.choose(est)
                self.prof_add('choose', _t0)
                _t_dec = time.perf_counter()
                hier_now = False
                if POLICY == "value":
                    pass                                    # per.choose 已经是「推几步 + 价值网络 + 保命检查」选的
                elif not per.labels or os.environ.get("RP_NOGOAL"):
                    m = (decide_shared(est, heading, m, self.frame_late()) if POLICY == "shared" else       # 规则还没确认：奖励不明，打分里只剩保命那几项
                         decide(est, heading, False, m) if self.auto else survival_move(est, m))
                elif HIER and self.auto and POLICY == "shared":
                    st = from_grid(est)
                    st.hud["score"] = self.gain * 1000 + len(est.body)   # 进展信号：回报或身长增加
                    m = str(self.hier.act(st, late=self.frame_late()).value)
                    hier_now = True
                else:
                    m = (decide_shared(est, heading, m, self.frame_late()) if POLICY == "shared" else
                         decide(est, heading, True, m) if self.auto else go_for_goal(est, m))
                self.prof_add("decide", _t_dec)
                self.prof_flush(steps)
                if per.labels and self.phase == "保命":
                    self.phase = "按规则行动"
                    rules = "，".join(f"{per.whats.get(sg) or '?'}是{per.kinds.get(sg)}" for sg in per.labels if per.kinds.get(sg))
                    self.say(f"规则确认了：{rules}。开始行动")
                # ---- 转圈自检：好一阵没得分、只在几个格子里转 → 整个画面交给模型 ----
                grew = self.auto and len(body) > last_len   # 身子变长 = 吃到了：不靠认字也知道有进展
                last_len = max(last_len, len(body))
                if grew:
                    self.hud.note("reward")                      # 程序自己看到吃到了：HUD 解析拿来对照、认没名目的数
                if self.score > last_score or grew:
                    last_score, gain_tot = max(self.score, last_score), tot
                    self.dos = []
                trail_heads = (trail_heads + [head])[-60:]
                since_gain = (since_gain if tot - gain_tot > 1 else set()) | {head}   # 上次得分以后走过的格子
                if stuck_job is not None and stuck_job.done():
                    self.thinking("stuck", False)                # 答回来了：不管后面怎么处理，都不在等了
                    try:
                        ans, sec = stuck_job.result()
                        self.say(f"模型看了整个画面（{sec:.1f} 秒）：{ans.get('why')} → 让控制器 {ans.get('do')}")
                        self.history.append(f"第 {r + 1} 局：{ans.get('why')} → {ans.get('do')}")
                        self.dos.append(ans.get("do"))
                        why_up = escalation_reason(self.dos, ans.get("why"), self.reach)
                        if why_up:
                            ans = dict(ans, do="tell_user", why=why_up)
                        mode, mode_until = ans.get("do"), tot + 25
                        self.phase = "按模型的指令调整"
                        if mode == "restart":
                            self.say("  按模型说的：这局没救了，按重来键重开")
                            self.win.key(self.restart_key)
                            self.just_restarted = True
                            quit_round = True
                            stuck_job = None
                            self.thinking("stuck", False)
                            break
                        if mode == "tell_user" and not why_up:   # 模型觉得这局走不通：只放弃这一局，后面的局照玩
                            self.say(f"  这局走不通（{ans.get('why')}），重开下一局")
                            self.win.key(self.restart_key)
                            self.just_restarted = True
                            quit_round = True
                            stuck_job = None
                            self.thinking("stuck", False)
                            break
                        if mode == "tell_user":                  # 同一个办法试了好几次都没用：整个停下告诉用户
                            self.say(f"  要告诉用户：{ans.get('why')}")
                            self.told_user = ans.get("why")
                            quit_round = True
                            stuck_job = None
                            self.thinking("stuck", False)
                            break
                        if mode == "relabel":
                            changed = False
                            for fx in ans.get("fix") or []:
                                for sg, wt in per.whats.items():
                                    if sg in self.user_set:
                                        continue                  # 你定的，模型改不了
                                    if wt and fx.get("what") and (fx["what"] in wt or wt in fx["what"]):
                                        role = llm_label.ROLE.get(fx.get("role"))
                                        if role and per.kinds.get(sg) != fx.get("role"):
                                            changed = True
                                            per.labels[sg] = {r: (0.9 if r == role else 0.05) for r in ("good", "bad", "none")}
                                            per.kinds[sg] = fx["role"]
                                            per.settled.discard(sg)
                                            self.say(f"  改正：{wt} → {fx['role']}")
                            if not changed:
                                mode = "go_goal"           # 要改的和现在的认识一样：没东西可改，直接去吃
                                self.say("  它要改的认识和现在一样，等于没改：改成直接沿最短的安全路线去吃")
                    except Exception as e:
                        self.say(f"模型出错：{e}")
                    stuck_job = None
                    self.thinking("stuck", False)
                if DEBUG and tot - gain_tot in (70, 90) and est.goals:
                    import pickle
                    TMP.mkdir(parents=True, exist_ok=True)
                    pickle.dump({"est": est, "heading": heading, "m": m}, open(TMP / f"stuck-{r}-{tot}.pkl", "wb"))
                circling = tot - gain_tot >= 60 and len(trail_heads) >= 60 and len(set(trail_heads)) <= 20
                no_progress = tot - gain_tot >= 100
                # 程序自己解释得了的没进展不问模型：奖励到得了、只是现在吃了会困死自己 → 控制器接着拉开身子等时机
                no_exit = bool(est.goals) and shortest_path(est, head, est.goals) is not None and plan_to_goal(est) is None
                by_body = bool(est.goals) and not no_exit and blocked_only_by_body(est, head)
                explained = tot - gain_tot < EXPLAIN_FOR and (no_exit or by_body)
                if explained and (circling or no_progress) and tot - stuck_asked >= 120:
                    stuck_asked = tot
                    why = "吃了以后没有退路，先拉开身子等时机" if no_exit else "被自己的身子挡住了，身子会挪开，等它让开"
                    self.say(f"控制器：{tot - gain_tot} 步没得分，原因自己算得出（{why}），不问模型")
                elif (stuck_job is None and self.auto and est.goals and tot - stuck_asked >= 120 and (circling or no_progress)
                      and grid_sim.bfs(est, head, est.goals) is None):
                    stuck_asked = tot                            # 活着、只是够不到：身子挪开、新奖励出来路就开了，先保命，不问模型
                    mode, mode_until, self.phase = "survive", tot + SURVIVE_FOR, "保命，等路打开"
                    self.say(f"控制器：{tot - gain_tot} 步没得分，奖励被挡住够不到，先保命绕着走，等路打开")
                elif stuck_job is None and tot - stuck_asked >= 120 and (circling or no_progress) and per.labels:
                    stuck_asked = tot
                    self.phase = "等模型看画面"
                    cells = sorted(set(trail_heads))
                    d = grid_sim.bfs(est, head, est.goals) if est.goals else None
                    reach = self.reach = ("到得了奖励，最短 " + str(d) + " 步") if d is not None else ("到不了任何奖励（路被挡住了）" if est.goals else "画面上没看到奖励")
                    why = f"在 {len(cells)} 个格子里转圈" if circling else f"走过 {len(since_gain)} 个格子"
                    self.say(f"控制器发现没有进展：{tot - gain_tot} 步没得分，{why}，{reach}，交给模型看整个画面")
                    beliefs = "；".join(f"{per.whats.get(sg) or '某种东西'} 当成 {per.kinds.get(sg) or ROLE_CN[max(per.belief(sg), key=per.belief(sg).get)]}"
                                       for sg in set(per.cls) if sg in per.cls)
                    facts = {"n": tot - gain_tot, "cells": cells, "cell": self.cell, "beliefs": beliefs,
                             "goals": list(est.goals), "k": len(since_gain), "reach": reach,
                             "history": "；".join(self.history[-6:]) + f"（之后一直没得分，已经玩了 {r + 1} 局，每局 {results} 分）" if self.history else "还没有"}
                    if not hasattr(self, "_pool"):
                        from concurrent.futures import ThreadPoolExecutor
                        self._pool = ThreadPoolExecutor(1)
                    stuck_job = self._pool.submit(ask_planner_when_stalled, rgb.copy(), per.context, facts)
                    self.thinking("stuck", True)
                if mode and tot >= mode_until:
                    mode, self.phase = None, "按规则行动"
                if mode and tot < mode_until:
                    if mode == "escape":
                        cx = sum(c[0] for c in trail_heads) / len(trail_heads)
                        cy = sum(c[1] for c in trail_heads) / len(trail_heads)
                        m = escape_loop_move(est, m, (cx, cy))
                    elif mode == "go_goal" and est.goals:
                        m = go_for_goal(est, m, commit=True)      # 上层指令 go_goal：放宽逃生路径约束
                    elif mode == "survive":
                        if est.goals and grid_sim.bfs(est, head, est.goals) is not None:
                            mode, self.phase = None, "按规则行动"   # 路开了：照常去吃
                        else:
                            m = survival_move(est, m)
                if set(est.goals) != goal_set:
                    goal_set, goal_since = set(est.goals), tot
                if not mode and not hier_now:              # 分层智能体由仲裁者自己做停滞处理
                    m2 = commit_if_stalled(est, m, tot - gain_tot, tot - goal_since >= COMMIT_AFTER)
                    if m2 != m and tot - gain_tot == COMMIT_AFTER:
                        self.say(f"控制器：{COMMIT_AFTER} 步没得分、奖励一直在原处，等也等不来，直接去吃")
                    m = m2
                if DEBUG:      # 早死诊断：留最后几步的画面和格子图（world model），死了以后对比
                    why = {str(sg): (per.kinds.get(sg), {k2: round(v2, 2) for k2, v2 in per.belief(sg).items()}, "试探中" if sg == per.trying else "",
                                     per.fixed.get(sg), dict((k2, round(v2, 2)) for k2, v2 in per.cls[sg].items() if k2 in ("good", "bad", "none", "rew", "eff")))
                           for sg in set(per.objs.values())} if getattr(per, "objs", None) else {}
                    self.trace = (getattr(self, "trace", []) + [(b.copy(), grid_text(est) + "\n" + "\n".join(f"  {k2}: {v2}" for k2, v2 in why.items()), head, heading, m, time.time())])[-6:]
                if DEBUG:
                    route = shortest_path(est, head, est.goals) if est.goals else None
                    self.lastlog = (getattr(self, "lastlog", []) + [f"步{steps} 头{head} 朝{heading} 身{est.body[:4]} 目标{list(est.goals)[:1]} 路{(route or [])[:4]} 吃{plan_to_goal(est) if est.goals else '-'} 选{m}"])[-6:]
                if False:
                    from . import lookahead as _s
                    sc = {a: round(_s.rollout(est, a, "none"), 1) for a in grid_sim.moves(est) if a != "stay"}
                    print(f"  步{steps} 头{head} 朝{heading} 目标{list(est.goals)[:3]} 墙{len(est.walls)} 坑{len(getattr(est,'pits',[]) or [])} 身长{len(est.body)} 打分{sc} 选{m}", flush=True)
                # 前后两帧用同一套「谁是什么」标：按现在知道的标（这一步里刚认出来的东西，前一帧也算认出来了，
                # 不然核对时会当成东西凭空消失又冒出来）
                role_now = lambda k: wm.role_of(per.kinds.get(k), per.fixed.get(k))
                wm_now = (W, H, [head] + body, heading, dict(getattr(per, "objs", None) or {}))
                if wm_s is not None:
                    self.record(wm.observe(*wm_s, role_now), wm_a, wm.observe(*wm_now, role_now), self.gain - wm_score)
                wm_s, wm_a, wm_score = wm_now, m if m in self.keys else heading, self.gain
                if m in self.keys and m != heading:
                    self.win.key(self.keys[m])
                if DEBUG:
                    self.lat = (getattr(self, "lat", []) + [time.time() - t_seen])[-200:]
                per.after(m, None, self.gain, False, 0)
                if getattr(self, "reward_end", None):        # 画面上出现了过关 / 输了：这一局结束
                    break
                lines = [f"{self.win.app}   第 {r + 1} 局  走了 {steps} 步  得分 {self.score}",
                         f"现在：{self.phase}    记忆：{len(per.labels)} 条规律",
                         "前几局：" + "  ".join(f"{x}分" for x in results[-8:]), ""]
                if renderer.SHOW and time.time() - getattr(self, "_shown", 0) > 0.3:   # 演示窗口（只在 RP_SHOW 调试时开）慢慢刷，不挡控制器
                    self._shown = time.time()
                    renderer.show(renderer.with_log_panel(b, lines + self.log[-18:], 1), "真实游戏 + 本地模型")
                    cv2.waitKey(1)
            per.after("up" if heading == "up" else heading, None, self.gain, getattr(self, "reward_end", None) != "win", 0)
            if not quit_round:
                self.record(wm.observe(*wm_s, lambda k: wm.role_of(per.kinds.get(k), per.fixed.get(k))) if wm_s is not None else None,
                            wm_a, None, None, done=True)      # 这一局就是这样输的：世界模型要学会这一条
            self.hud.note("death")
            if DEBUG:
                print("  死前：\n    " + "\n    ".join(getattr(self, "lastlog", [])), flush=True)
                if steps < 60 and getattr(self, "trace", None):
                    dump_failure_trace(self.trace, str(TMP / f"death-{int(time.time())}-r{r}-s{steps}"))
                self.trace = []
                self.lastlog = []
            if getattr(self, "told_user", None):
                if steps >= 5:                              # 停下前这一局也算：分数报上去（录像、结果里都有）
                    results.append(self.score)
                    self.say(f"第 {r + 1} 局结束：走了 {steps} 步，得分 {self.score}")
                self.say(f"停下不玩了，告诉用户：{self.told_user}")
                break
            if steps >= 5:
                results.append(self.score)
                zero_rounds = zero_rounds + 1 if self.score == 0 else 0
            if stuck_job is not None:                       # 死了以后才回来的话：等它，下一局照做
                ans, sec = stuck_job.result()
                stuck_job = None
                self.thinking("stuck", False)
                self.say(f"模型看了整个画面（{sec:.1f} 秒，回来时这局已经结束）：{ans.get('why')} → {ans.get('do')}")
                self.history.append(f"第 {r} 局：{ans.get('why')} → {ans.get('do')}")
                self.dos.append(ans.get("do"))
                why_up = escalation_reason(self.dos, ans.get("why"), self.reach)
                if why_up:
                    ans = dict(ans, do="tell_user", why=why_up)
                if ans.get("do") == "tell_user":
                    self.say(f"停下不玩了，告诉用户：{ans.get('why')}")
                    break
                mode, mode_until = ans.get("do"), tot + 25
            elif zero_rounds >= 3 and per.labels:
                zero_rounds = 0
                rgb_end = self.slow.latest()[0]
                self.say(f"控制器发现没有进展：连着 3 局 0 分（每局 {', '.join(str(x) for x in results[-3:])} 分），在结算画面上交给模型看")
                beliefs = "；".join(f"{per.whats.get(sg) or '某种东西'} 当成 {per.kinds.get(sg)}" for sg in per.labels)
                facts = {"n": tot - gain_tot, "cells": [], "cell": self.cell, "beliefs": beliefs, "goals": [],
                         "k": len(since_gain), "reach": "连着 3 局都没吃到东西就死了",
                         "history": "；".join(self.history[-6:]) + f"（之后一直没得分，每局 {results} 分）" if self.history else "还没有"}
                self.thinking("stalled", True, stop=True)
                try:
                    ans, sec = ask_planner_when_stalled(rgb_end, per.context, facts)
                finally:
                    self.thinking("stalled", False)
                self.say(f"模型看了整个画面（{sec:.1f} 秒）：{ans.get('why')} → {ans.get('do')}")
                self.history.append(f"第 {r} 局结束后：{ans.get('why')} → {ans.get('do')}")
                self.dos.append(ans.get("do"))
                why_up = escalation_reason(self.dos, ans.get("why"), self.reach)
                if why_up:
                    ans = dict(ans, do="tell_user", why=why_up)
                if ans.get("do") == "tell_user":
                    self.say(f"停下不玩了，告诉用户：{ans.get('why')}")
                    break
                mode, mode_until = ans.get("do"), tot + 25
            if steps < 5 and redo < 3:
                redo += 1
                continue                                   # 重来时赶上上一局收尾：不算，再开一次
            rw = getattr(self, "reward", None)
            self.say(f"第 {r + 1} 局结束：走了 {steps} 步，得分 {self.score}，进展 {self.gain:g}"
                     + (f"（{'过关' if self.reward_end == 'win' else '输了'}）" if getattr(self, "reward_end", None) else "")
                     + f"（找到我：{found_by}）")
            if rw is not None:
                rw.end_round()
                self.review_reward()
            self.round_highlights(self.score)
            self.keep_records(best=self.score, rounds=1, longest=round(time.time() - self.round_t0),   # 每局打完就存：中途停下也不丢
                              streak=getattr(per, "max_streak", 0))
            self.save(per)                                 # 每局结束就存：中途停下也不丢，记忆窗口一局一局看得到
            r += 1
            self.maybe_learn_world_model()
        if DEBUG and getattr(self, "lat", None) and getattr(self, "ticks", None):
            import statistics as st
            print(f"  看到蛇头动了到按下键：中位 {st.median(self.lat)*1000:.0f} 毫秒，最慢 {max(self.lat)*1000:.0f} 毫秒；"
                  f"每走一格（看到的间隔）中位 {st.median(self.ticks)*1000:.0f} 毫秒", flush=True)
        self._hud_stop = True
        self.stop_capture()
        self.say(f"HUD 解析一共认了 {self.hud.reads} 次字")
        if results:
            self.say(f"高光：全部打完 {len(results)} 局，最高 {max(results):g}")
        self.save(per, quiet=True)                         # 最后一局没打完就停的：把这一段也存上，不再报一遍
        for t in self.log:
            if t.startswith(("问模型", "模型", "控制器发现", "  改正", "  按模型", "  要告诉", "  它要改", "停下不玩", "保命中", "规则确认", "记忆里有", "告诉模型")):
                print("  " + t, flush=True)
        if renderer.SHOW:                                  # 没开过窗口就不碰图形界面：macOS 上它会把程序带到前台
            cv2.destroyAllWindows()

    def fresh_frame(self):
        """按键以后要看的那一张：一定是现在之后截的。持续推流时等一张新帧；后备截图模式直接现截（后台那张可能是按键前的）。"""
        if isinstance(self.slow, env.PolledFrames):
            return self.win.grab()
        return self.slow.newer(time.monotonic(), timeout=0.3)[0]

    # ---- 下落摆放类：外层循环一样（试键、确认、核对、卡住上报、存知识），控制器换成 falling_controller ----
    def run_falling(self, rounds):
        from . import code_world_model as cwm
        from . import falling_controller as fc
        from . import imagination
        app = self.win.app
        self.slow = env.stream(self.win, fps=30)
        self.fast = self.slow
        self.start_hud()
        rgb = self.slow.latest()[0]
        know = {} if os.environ.get("RP_FRESH") else fc.load_know(app)
        i = self.info
        mk, pk = i.get("move_keys") or {}, i.get("piece_keys") or {}
        if not know.get("genre"):
            know = {"genre": i.get("genre"), "rules": fc.clean_rules(i.get("rules")), "score": i.get("score"),
                    "keys": {"左": mk.get("left"), "右": mk.get("right"), "转": pk.get("转") or mk.get("up"),
                             "直接落下": pk.get("直接落下"), "下": pk.get("下") or mk.get("down"), "重来": self.restart_key}}
        know["words"] = " ".join(b.text for b in self.ocr.read(rgb))[:400]     # 画面上的说明文字：修规则时给模型看
        fc.save_know(app, know)
        self.say(f"键：{know['keys']}；规则（先验）：{know['rules']}；得分看「{know.get('score')}」")
        results, low = [], 0
        for r in range(rounds):
            self.win.key(self.restart_key)
            time.sleep(0.6)
            self.hud.new_episode()
            self.score = 0
            placed = fc.play_round(app, self.win, self.fresh_frame, know["keys"], fc.clean_rules(know.get("rules")),
                                   know, seconds=float(os.environ.get("RP_SECONDS", 600)),
                                   score_now=lambda: self.hud.get("score"), say=self.say)
            time.sleep(0.8)
            results.append({"score": self.score, "placed": placed})
            know.setdefault("games", []).append({"at": time.strftime("%m-%d %H:%M"), "score": self.score, "placed": placed})
            fc.save_know(app, know)
            self.say(f"第 {r + 1} 局：得分 {self.score}，放了 {placed} 块。这个游戏每局：" +
                     "  ".join(f"{g['score']}" for g in know["games"]))
            # 局与局之间：世界模型拿新经历核对、修；再在想象里练打分权重
            code, acc = cwm.learn(app, log=self.say)
            low = low + 1 if acc < 0.8 else 0
            if low >= 3:                       # 修了三局还是推不准：办法没用，停下告诉用户
                self.told_user = f"这个游戏的规则我学不会：世界模型修了 {low} 局，一步预测还是只对 {acc:.0%}"
                self.say(f"停下不玩了，告诉用户：{self.told_user}")
                break
            if acc < 0.8:
                self.say(f"世界模型只推对 {acc:.0%}：下一局先按规则说法玩，接着修")
            imagination.learn(app, log=self.say)
            know = fc.load_know(app) | {"words": know.get("words")}
        self._hud_stop = True
        self.stop_capture()
        self.say("学习曲线（每局得分）：" + " → ".join(str(x["score"]) for x in results))
        return results

    # ---- 记忆：存在项目的 state.db（记忆窗口「学会的本事 › 画面上的东西」），你改的说了算 ----
    def book(self):
        if not hasattr(self, "_book"):
            from cyber_worker.engine.things import ThingBook
            from cyber_worker.infra.sqlite.db import connect
            from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
            self._book = ThingBook(SqliteRecordStore(connect(USER_DB), "thing"))
            self.user_set = set()
        return self._book

    def fill_verbs(self, per):
        """记忆里早就认识、没配动词的东西（以前认的）：后台问一句文字，字幕就能说「吃到苹果」「掉进黑洞」。
        问到的下一次存记忆时一起存，以后不再问；问不到就一直用「碰到」。"""
        missing = {}
        for s, name in per.whats.items():
            if name and s not in per.verbs and not any(w in name for w in ("背景", "文字", "空地")):
                missing.setdefault(name, []).append(s)
        if not missing or os.environ.get("RP_NOMEM"):
            return

        def ask():
            try:
                got = llm_label.verbs_for(self.win.app, list(missing))
            except Exception as e:  # 问不到就用「碰到」，不影响玩
                self.say(f"  配动词没成：{e}")
                return
            for name, verb in got.items():
                for s in missing.get(name, ()):
                    per.verbs[s] = verb
            self.say(f"  配好了动词：{got}")
        threading.Thread(target=ask, daemon=True).start()

    def _apply(self, per, s, r):
        """一种东西照记忆里的类别：good 去拿；wall / bad / enemy 别进；none 当没有。"""
        role = {"good": "good", "none": "none"}.get(r["role"], "bad")
        per.labels[s] = {x: (0.95 if x == role else 0.025) for x in ("good", "bad", "none")}
        per.kinds[s], per.whats[s] = r["detail"] or r["kind"], r["name"]
        if r.get("verb"):
            per.verbs[s] = r["verb"]
        if r["by"] in ("user", "seen"):                  # 人工标注、亲身观测过的是定论，不再问
            per.asked.add(s)
            per.settled.add(s)
        else:                                            # 模型先验：先照着用，这一局见到时再问一次确认
            per.asked.discard(s)
            per.settled.discard(s)
        if r["by"] == "user":
            self.user_set.add(s)
        if r["by"] in ("user", "seen") and r["role"] != "enemy":
            per.fixed[s] = r["role"]                     # 确认过的角色直接决定怎么对待；敌人还要看它怎么动
        else:
            per.fixed.pop(s, None)

    # ---- 代码世界模型（走格子类）：记经历、局与局之间在子进程里学 / 修，学准了换掉手写的前向模型 ----
    def start_world_model(self, rgb):
        from . import code_world_model as cwm
        from .replay_buffer import ReplayBuffer
        app = self.win.app
        self.replay = None if os.environ.get("RP_NOREPLAY") else ReplayBuffer(app, "grid_move")
        self.wm_proc, self.wm_seen = None, len(self.replay) if self.replay is not None else 0
        if self.replay is None:   # 注意：ReplayBuffer 有长度，空的时候是「假」，只能用 is None 判断
            return
        words = " ".join(b.text for b in self.ocr.read(rgb))[:400] if getattr(self, "ocr", None) else ""
        i = self.info or {}
        ctx = {"words": words, "rules": f"类型 {i.get('type')}，目标：{i.get('goal')}；" +
               "".join(f"「{t.get('looks')}」猜是{t.get('guess')}；" for t in (i.get('things') or []))}
        (cwm.KNOW / f"{app}.grid_move.context.json").write_text(json.dumps(ctx, ensure_ascii=False))
        f = cwm.spec_of("grid_move").code_path(app)
        if f.exists():
            trans = self.replay.load()
            acc, _ = cwm.check(f.read_text(), trans, "grid_move") if trans else (0.0, [])
            self.adopt_world_model(f.read_text(), acc, len(trans))
        else:
            self.say(f"世界模型：还没学，先用手写的前向模型；已有 {self.wm_seen} 条经历")

    def adopt_world_model(self, code, acc, n):
        from . import code_world_model as cwm
        from .genre.templates.grid_move import GridMove, LearnedGridMove
        if code and acc >= TRUST_WORLD_MODEL:
            use_world_model(LearnedGridMove(cwm.compile_step(code, "grid_move"), acc))
            self.say(f"世界模型：用学出来的代码（{n} 条经历里一步预测准确率 {acc:.0%}）")
        else:
            use_world_model(GridMove())
            self.say(f"世界模型：学出来的只推对 {acc:.0%}（要 {TRUST_WORLD_MODEL:.0%}），先用手写的前向模型")

    def record(self, s, a, s2, r=None, done=False):
        if getattr(self, "replay", None) is not None and s is not None and a:
            self.replay.add(s, {"key": a}, s2, r, done)

    def maybe_learn_world_model(self):
        """经历多了 LEARN_EVERY 条就在子进程里学 / 修（模型写代码要几分钟，控制器照常玩）；学完下一局换上。"""
        import subprocess
        if getattr(self, "replay", None) is None:
            return
        if self.wm_proc is not None:
            if self.wm_proc.poll() is None:
                return
            self.wm_proc = None
            out = (TMP / "world_model_learn.log").read_text().strip().splitlines()
            self.say(f"世界模型学完：{out[-1] if out else '（没有输出）'}")
            from . import code_world_model as cwm
            f = cwm.spec_of("grid_move").code_path(self.win.app)
            if f.exists():
                trans = self.replay.load()
                self.adopt_world_model(f.read_text(), cwm.check(f.read_text(), trans, "grid_move")[0], len(trans))
        n = len(self.replay)
        if n - self.wm_seen < LEARN_EVERY:
            return
        self.wm_seen = n
        log = open(TMP / "world_model_learn.log", "w")
        self.wm_proc = subprocess.Popen([sys.executable, "-m", "cyber_worker.game.code_world_model", self.win.program, "grid_move"],
                                        stdout=log, stderr=subprocess.STDOUT)
        self.say(f"世界模型：{n} 条经历，后台开始学 / 修")

    def load(self, per):
        if os.environ.get("RP_NOMEM"):                # 随机换皮测试：每局都是新样子，不读也不写记忆（不然记忆被测试塞满）
            self._seen_roles = {}
            self.say("随机换皮测试：不用记忆")
            return
        roles = self.book().roles(self.win.app)
        self._seen_roles = {}
        if not roles:
            self.say("这个游戏第一次玩，记忆里没有")
            return
        for key, r in roles.items():
            try:
                s = ast.literal_eval(key)
            except (ValueError, SyntaxError):
                continue
            if primary(s) in per.mine or primary(s) == per.me:
                continue                              # 我自己的身子：程序已经知道，不用记忆里的
            if r["memo"]:
                per.cls[s] = dict(r["memo"], seen=0, native=True, _base=dict(r["memo"]))
            self._apply(per, s, r)
            self._seen_roles[key] = (r["kind"], r["by"])
            who = {"user": "你定的", "seen": "亲身碰过", "model": "模型猜的"}[r["by"]]
            self.say(f"记忆里有：{r['name'] or r['kind']} → {r['kind']}（{who}）")

    def sync(self, per):
        """玩的时候你在记忆窗口里改了：马上按新的来（每秒看一次）。"""
        if time.time() - getattr(self, "_synced", 0) < 1.0:
            return
        self._synced = time.time()
        for key, r in self.book().roles(self.win.app).items():
            if r["by"] != "user" or self._seen_roles.get(key) == (r["kind"], r["by"]):
                continue
            try:
                s = ast.literal_eval(key)
            except (ValueError, SyntaxError):
                continue
            self._apply(per, s, r)
            self._seen_roles[key] = (r["kind"], r["by"])
            self.say(f"你在记忆里改了：{r['name'] or '这种东西'} → {r['kind']}，马上按新的来")

    def snap(self, per, g, b):
        """新见到的东西截一张小图（一格大小），存记忆时一起存。"""
        import base64
        pics = self.__dict__.setdefault("pics", {})
        c = self.cell
        for (x, y), s in g.items():
            if s in pics or primary(s) == per.me or primary(s) in per.mine:
                continue
            tile = b[y * c:(y + 1) * c, x * c:(x + 1) * c]
            if tile.shape[0] != c or tile.shape[1] != c:
                continue
            ok, png = cv2.imencode(".png", cv2.cvtColor(cv2.resize(tile, (36, 36), interpolation=cv2.INTER_NEAREST), cv2.COLOR_RGB2BGR))
            if ok:
                pics[s] = "data:image/png;base64," + base64.b64encode(png.tobytes()).decode()

    def save(self, per, quiet=False):
        if os.environ.get("RP_NOMEM"):
            return
        book, n = self.book(), 0
        pics = getattr(self, "pics", {})
        for s, k in per.cls.items():
            if primary(s) in per.mine or primary(s) == per.me:
                continue
            kind = label_from_experience(k)
            said = per.kinds.get(s)
            if kind == "空地" and said in POSITIVE:
                kind = None                               # 碰了当下没事只说明不危险，不说明没用（道具的好处常常是延后的）
            name = per.whats.get(s, "")
            memo = {x: y for x, y in k.items() if x not in ("look", "seen", "native", "_base")}
            new = {x: y - (k.get("_base", {}).get(x, 0)) for x, y in memo.items() if isinstance(y, (int, float))}
            touched = int(round(new.get("good", 0) + new.get("bad", 0) + new.get("none", 0)))
            if kind is not None:
                if s in self.user_set and llm_label.ROLE.get(kind) != llm_label.ROLE.get(said):
                    self.say(f"「{name or said}」你定的是{said}，这次碰的结果像{kind}：按你定的，记一笔对不上")
                elif said and s not in self.user_set and llm_label.ROLE.get(said) != llm_label.ROLE.get(kind):
                    self.say(f"模型说「{name}」是{said}，亲身碰过是{kind}：按亲身的记")
                book.learn(self.win.app, repr(s), by="seen", kind=kind, name=name, pic=pics.get(s, ""), touched=touched,
                           score=new.get("rew", 0), deaths=int(new.get("kill", 0)), memo=memo, verb=per.verbs.get(s, ""))
                k["_base"] = {x: y for x, y in memo.items() if isinstance(y, (int, float))}  # 每局都存：下次只加这之后碰的
                n += 1
            elif said and repr(s) not in getattr(self, "_seen_roles", {}):   # 没碰过、记忆里也没有：先记下模型猜的
                book.learn(self.win.app, repr(s), by="model", kind=said, name=name, pic=pics.get(s, ""), memo=memo,
                           verb=per.verbs.get(s, ""))
                self._seen_roles = getattr(self, "_seen_roles", {}) | {repr(s): (said, "model")}  # 下一局不再重记
                n += 1
        if not quiet:
            self.say(f"记下 {n} 种东西 → 记忆「{self.win.app}」")

if __name__ == "__main__":
    GameAgent(sys.argv[1] if len(sys.argv) > 1 else "练习实时贪吃蛇").run(int(sys.argv[2]) if len(sys.argv) > 2 else 3)
