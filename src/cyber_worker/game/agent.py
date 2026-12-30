"""游戏代理（game agent）：真实游戏窗口上的外层控制循环。只看画面，不读游戏内部数据。

  开局：模型看画面给出先验（玩法类型、按键、规则、得分在哪）
  → 控制器做主动性检测（按键看谁跟着动，认出「我」）、试键、试玩，结果交回模型确认
  → 每一步：编码器把画面读成物体 → 世界模型推演 → 规划选动作 → 按键 → 经历写进经验回放
  → 世界模型预测和实际对不上、或者长时间没进展：交给模型修（同一招 3 次没用就停下告诉用户）
  → 确认过的知识存进记忆（物体角色：用户 > 亲身经历 > 模型），下一局直接用。

  python agent.py 练习实时贪吃蛇 [局数]
"""
import json
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from cyber_worker.automation.vision.ocr import Ocr

from . import entity_model, env, grid_sim, llm_label, renderer
from .behavior import HierarchicalAgent
from .color_names import color_name
from .entity_model import primary
from .grid_sim import DELTA
from .state import from_grid
from .viewport import Viewport
from .world_model_specs import grid_move as wm

DEBUG = os.environ.get("RP_DEBUG")
from cyber_worker.game.agent_find import (  # noqa: F401
    LOOK_MATCH,
    FindMeMixin,
    cell_color,
    grid_edges,
)
from cyber_worker.game.agent_reward import (  # noqa: F401
    MEASURED,
    RewardMixin,
)
from cyber_worker.game.agent_rules import (  # noqa: F401
    DIRS,
    KEYSETS,
    RulesMixin,
)
from cyber_worker.game.agent_things import (  # noqa: F401
    POSITIVE,
    ThingsMixin,
    label_from_experience,
)
from cyber_worker.game.agent_world import (  # noqa: F401  # noqa: F401
    LEARN_EVERY,
    SHIELD,
    TRUST_WORLD_MODEL,
    WorldModelMixin,
    decide_shared,
    use_world_model,
)

from .paths import TMP

ROLE_CN = {"good": "奖励", "bad": "危险", "none": "空地"}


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
HIER = os.environ.get("RP_HIER", "1") == "1"   # 规则已知的自动移动网格游戏由分层智能体（behavior.HierarchicalAgent）决策；0 = 回退旧决策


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


class GameAgent(RewardMixin, RulesMixin, FindMeMixin, ThingsMixin, WorldModelMixin):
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
                     else Viewport(self.win, self.box, say=self.say))   # 画面大小不变；窗口变了自己重新对位
        self._used_t = 0.0

    def stop_capture(self):
        for s in {id(x): x for x in (getattr(self, "fast", None), getattr(self, "slow", None)) if x}.values():
            if s:
                s.stop()

    def fresh(self):
        """等一张比上次用过的更新的游戏区画面。"""
        b, t = self.fast.newer(self._used_t, timeout=0.2)   # 画面不动时系统不发新帧，别干等
        self._used_t = t
        self.box = getattr(self.fast, "box", self.box)      # 窗口变了、视口换了区域：跟着换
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
                lines = [f"{self.win.program}   第 {r + 1} 局  走了 {steps} 步  得分 {self.score}",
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


if __name__ == "__main__":
    GameAgent(sys.argv[1] if len(sys.argv) > 1 else "练习实时贪吃蛇").run(int(sys.argv[2]) if len(sys.argv) > 2 else 3)
