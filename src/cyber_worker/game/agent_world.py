"""世界模型：学这个游戏怎么动、下落类游戏的玩法"""

import json
import os
import sys
import time

from . import env
from .paths import TMP

# shared：通用搜索 + 共用的手写价值函数（genre/）；value：往前推几步 + 学出来的价值网络（lookahead.py 的 value_net）+ 保命检查；
# old：最早的专用写法
_GRID = None


TRUST_WORLD_MODEL = 0.95     # 学出来的世界模型在经历上一步预测准确率到这么高，才拿来换掉手写的前向模型


LEARN_EVERY = 150           # 经历每多这么多条，局与局之间在后台学 / 修一次世界模型


def use_world_model(template):
    """换前向模型（forward model）：手写的 GridMove，或拿经历核对过的 LearnedGridMove。"""
    global _GRID
    _GRID = template


class WorldModelMixin:
    """GameAgent 的一部分（mixin）：世界模型：学这个游戏怎么动、下落类游戏的玩法"""

    # ---- 下落摆放类：外层循环一样（试键、确认、核对、卡住上报、存知识），控制器换成 falling_controller ----
    def run_falling(self, rounds):
        from . import code_world_model as cwm
        from . import falling_controller as fc
        from . import imagination
        app = self.win.program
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

    # ---- 代码世界模型（走格子类）：记经历、局与局之间在子进程里学 / 修，学准了换掉手写的前向模型 ----
    def start_world_model(self, rgb):
        from . import code_world_model as cwm
        from .replay_buffer import ReplayBuffer
        app = self.win.program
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
            f = cwm.spec_of("grid_move").code_path(self.win.program)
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
