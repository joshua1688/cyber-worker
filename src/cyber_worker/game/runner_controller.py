"""跑酷躲避类（runner）的控制器：小恐龙、横版跑酷这一类通用，不针对哪一个游戏。

和别的玩法同一个结构：
  动作      不动 / 跳 / 蹲（这一类唯一手写的部分）
  前向模型  按了以后会怎样：开局按一下跳，量出「我」的跳跃弧线、按键到画面反应的延迟；蹲下有多矮也按一下量；
            障碍物朝我过来的速度靠跟踪它们来量。都从实测来，不写死
  决策      在这个模型里往前推几种做法（现在跳、等一会儿再跳、蹲、不动），挑躲得开、离障碍最远的；一样安全就先不动
  感知      「我」= 按跳键以后往上动的那一块；障碍 = 我前面、在我够得着的高度里的前景块；画面整个停住 = 输了
  学        每次输了看是怎么撞上的（往上跳时撞的 = 跳晚了，往下落时撞的 = 跳早了），调延迟的估计
"""
import time

import cv2
import numpy as np

from cyber_worker.game.runner_perception import (
    STILL_PX,
    PerceptionMixin,
)
from cyber_worker.game.thing_memory import (
    FG,
    ThingMemory,
)

from . import affordance, env, view
from .viewport import Viewport

DEAD_STILL = 0.5     # 画面停住这么多秒 = 这局结束了
HORIZON = 1.4        # 往前推几秒
DT = 1 / 60
PAD = 3              # 包围盒往里缩几像素（像素画的角是空的）
VIEW_SIDE = 960      # 游戏画面长边最多这么多像素再看（各项像素阈值按这个大小调的；窗口开得大就缩到这么大）


def changed(a, b):
    return int((np.abs(a.astype(np.int16) - b.astype(np.int16)).sum(2) > FG).sum())


class RunnerController(PerceptionMixin):
    def __init__(self, agent):
        self.a, self.win, self.say = agent, agent.win, agent.say
        info = agent.info or {}
        mk, ok = info.get("move_keys") or {}, info.get("other_keys") or {}
        known = set(env.KEYCODE)
        pick = lambda *xs: next((x.lower() for x in xs if x and x.lower() in known), None)
        self.move_keys = {d: k.lower() for d, k in mk.items() if k}   # 模型猜的方向键：摸键时先试
        self.jump = pick(ok.get("跳"), mk.get("up"), "space")
        self.crouch = pick(mk.get("down"), "down")
        self.restart = pick(ok.get("重来"), self.jump)
        self.latency = 0.05          # 按键到画面有反应（秒），实测后更新
        self.when = None             # （旧的起跳门槛，留着兼容记录）
        self.bias = 0.0              # 速度、延迟量偏的那一点（秒）：每跳一次学一次
        self.speed = None            # 障碍朝我过来多快（像素 / 秒）

    def press(self, k):
        """按一下键：先确认游戏窗口在最前面（浏览器开着好几个窗口时，按键会进最前面那个），不在就不按。"""
        if not self.win.ensure_front():
            self.say(f"  游戏窗口不在最前面、也提不上来：这一下没按（免得打进别的窗口）；最前面的是「{self.win.front_title()}」，要的是「{self.win.title}」")
            return False
        self.win.key(k)
        return True

    START_WORDS = ("restart", "play again", "try again", "retry", "replay", "start", "play",
                   "重新开始", "再来一次", "再玩一次", "重来", "再来", "开始游戏", "开始")      # 越靠前越优先
    AVOID_WORDS = ("continue", "广告", "watch", "video", "reward", "复活", "看视频", "继续")  # 「看广告复活」之类不点

    def click_start(self):
        """很多网页游戏开始、重来要用鼠标点按钮：认字找「RESTART / 开始游戏 / 再来一次」这类按钮去点
        （「看广告继续」这类不点）。先在后台点（不动你的鼠标）；画面没反应再用真鼠标点一下，点完把鼠标放回原处。"""
        import re

        import Quartz
        full = self.win.grab()
        ox, oy = 0, 0
        frames = getattr(self, "frames", None)
        area = getattr(frames, "box", None) or getattr(self.a, "llm_box", None) or getattr(self, "box", None)   # 只在游戏区域里找：别点到网页上别的「开始」、广告
        rgb = full
        if area:
            ox, oy = area[0], area[1]
            rgb = full[area[1]:area[3], area[0]:area[2]]
        try:
            boxes = self.a.ocr.read(rgb)
        except Exception:
            return False
        best = None
        for bx in boxes:
            t = bx.text.strip().lower()
            if any(w in t for w in self.AVOID_WORDS) or re.search(r"\bad\b", t):
                continue
            for rank, w in enumerate(self.START_WORDS):
                if w in t and (best is None or rank < best[0]):
                    best = (rank, bx)
                    break
        if best is None:
            return False
        bx = best[1]
        b = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, self.win.wid)[0]["kCGWindowBounds"]
        H, W = full.shape[:2]
        sx, sy = b["Width"] / W, b["Height"] / H
        pt = (b["X"] + (ox + bx.center[0]) * sx, b["Y"] + (oy + bx.center[1]) * sy)

        def click(post):
            for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
                post(Quartz.CGEventCreateMouseEvent(None, kind, pt, Quartz.kCGMouseButtonLeft))
                time.sleep(0.05)
        before = self.win.grab()
        click(lambda ev: Quartz.CGEventPostToPid(self.win.pid, ev))
        time.sleep(0.8)
        if changed(before, self.win.grab()) > 2000:
            self.say(f"  自动点了「{bx.text}」（后台点的，没动你的鼠标）")
            return True
        import subprocess
        here = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        # 真鼠标：程序不在前台时，第一下只会把它切到前台、传不进网页；鼠标也要先移到按钮上
        subprocess.run(["osascript", "-e", f'tell application "{self.win.app}" to activate'], capture_output=True, timeout=5)
        time.sleep(0.4)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, pt, 0))
        time.sleep(0.15)
        click(lambda ev: Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev))
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, here, 0))
        time.sleep(0.8)
        self.say(f"  自动点了「{bx.text}」（后台点没反应，用真鼠标点了一下，点完放回原处）")
        return True

    def wait_moving(self, seconds=30):
        """游戏停在结束画面（要用鼠标点「重来」的网页游戏）：按一下跳键试试；不动就自己找按钮点；还不动就等人点。"""
        self.press(self.jump)
        time.sleep(0.5)
        a = self.win.grab()
        time.sleep(0.4)
        if changed(a, self.win.grab()) < 2000 and self.click_start():
            time.sleep(0.5)
        a = self.win.grab()
        t0, told = time.time(), False
        while time.time() - t0 < seconds:
            time.sleep(0.5)
            b = self.win.grab()
            if changed(a, b) > 2000:
                if told:
                    self.say("  画面动起来了，开始")
                return True
            if not told:
                self.say(f"  画面不动：多半停在结束画面、要用鼠标点「重来」。等你点一下（最多 {seconds} 秒）")
                told = True
            a = b
        return False

    def pick_box(self):
        """模型给了框：在框里按画面在动的地方收紧，再用光流核对是不是真的在横着（竖着）滚。没给框就自己找。"""
        llm = getattr(self.a, "llm_box", None)
        cam = getattr(self.a, "camera", "scroll_h")
        if llm is None:
            box = self.motion_box()
            return box, "模型没给框，按画面在动的地方找"
        for _ in range(3):
            frames = self.collect()
            box, note = view.refine_moving(frames, llm)
            bad = view.check(cam, view.flow(frames, box))
            if bad is None:
                return box, note
            note += f"；核对：{bad}"
            time.sleep(0.6)                          # 多半是一开局就撞了、画面停住：等一下再按一次
        return box, note

    def start_stream(self):
        self.box, note = self.pick_box()
        if self.box is None:
            return False
        self.say(f"跑酷：游戏区域 {self.box}（{note}）")
        self.frames = Viewport(self.win, self.box, max_side=VIEW_SIDE, say=self.say)
        self.t_seen = 0.0
        self.bg, self.bg_at = None, 0
        return True

    def frame(self, timeout=0.1):
        f, t = self.frames.newer(self.t_seen, timeout)
        self.t_seen = t
        return f, t

    def warm_speed(self):
        """开第一局之前先看半秒地面滚动，把速度量出来（游戏已经在跑：第一棵仙人掌可能在速度量出来之前就到）。"""
        prev, pt, t0 = None, None, time.time()
        while time.time() - t0 < 0.6:
            f, t = self.frame()
            if f is None:
                continue
            self.blobs(f)                                 # 顺便认出地面线
            if prev is not None and t > pt:
                self.ground_speed(prev, f, t - pt)
            prev, pt = f, t
        if self.speed:
            self.start_speed = self.start_speed if getattr(self, "start_speed", None) else self.speed
            self.say(f"跑酷：开局前量到地面速度 {self.speed:.0f} 像素/秒")

    def update_arc(self, arc):
        """用最近几跳实际量到的弧线更新前向模型（开局只量了一跳，会不准；有的游戏跑得越快跳得越远）。
        也顺便校准延迟：按键以后真正离地的时刻，比以为的晚就是延迟估小了。"""
        rise = [s for s, lift in arc if lift > 3]
        if len(arc) < 8 or not rise or max(l for _, l in arc) < 0.5 * self.top:
            return
        self.latency = max(0.0, self.latency + 0.5 * rise[0])
        arc = [(s - rise[0], l) for s, l in arc if s >= rise[0]]
        self.arcs = (getattr(self, "arcs", []) + [arc])[-5:]
        bins = {}
        for one in self.arcs:
            for s, l in one:
                bins.setdefault(round(s / 0.02), []).append(l)
        merged = [(k * 0.02, float(np.median(v))) for k, v in sorted(bins.items()) if len(v) >= max(1, len(self.arcs) // 2)]
        end = next((i for i, (s, l) in enumerate(merged) if i > 3 and l <= 2), len(merged))
        if end >= 6:
            self.arc = merged[:end]
            self.air_time = self.arc[-1][0]
            self.top = max(l for _, l in self.arc)

    def lift_at(self, s):
        """起跳后 s 秒离地多高（照量出来的弧线插值）。"""
        if s < 0 or not self.arc or s > self.air_time:
            return 0.0
        ts = [t for t, _ in self.arc]
        return float(np.interp(s, ts, [lift for _, lift in self.arc]))

    def prior(self, b):
        """形状先验：又矮又扁的是地形（地面鼓起来的小包），走得过去；别的先当危险。只是先验，表里的说了算。"""
        _, _, w, h = b
        return "没用的" if (h < 0.25 * self.me_h and w > 3 * h) else "危险"

    def ground_speed(self, prev, cur, dt):
        """地面往后滚多快（像素 / 秒）：地面线下面那一条（小石子、花纹跟着地面一起滚）整条平移了多少。
        用相位相关（phase correlation）：专门算两张图整体平移多少，一帧挪十几像素也算得准；
        这一条里的东西都是一起动的（障碍物立在地面上，和它一样快），不会被别的东西带偏。"""
        floor = getattr(self, "floor", None)
        if floor is None or prev is None or dt <= 0:
            return
        y0, y1 = min(cur.shape[0] - 2, floor + 2), min(cur.shape[0], floor + 18)
        if y1 - y0 < 6:
            return
        x1 = cur.shape[1]
        x0 = min(x1 - 50, self.me_x + self.me_w + 10)           # 我脚下那一截不要（我不跟着地面走）
        a = cv2.cvtColor(prev[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY).astype(np.float32)
        b = cv2.cvtColor(cur[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY).astype(np.float32)
        if a.std() < 2:
            return
        win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
        (sx, sy), resp = cv2.phaseCorrelate(a, b, win)
        if resp < 0.05 or abs(sy) > 3 or abs(sx) > 0.25 * a.shape[1] or sx > -0.3:
            return
        v = -sx / dt
        self.speed = v if self.speed is None else 0.7 * self.speed + 0.3 * v
        self.dt = dt

    def update_speed(self, prev, now, dt):
        if not prev or not now or dt <= 0:
            return
        moves = []
        for p in prev:
            cand = [c for c in now if abs(c[1] - p[1]) < 10 and abs(c[3] - p[3]) < 10 and 0 < p[0] - c[0] < 80]
            if cand:
                c = min(cand, key=lambda c: p[0] - c[0])
                moves.append((p[0] - c[0]) / dt)
        if moves:
            v = float(np.median(moves))
            self.speed = v if self.speed is None else 0.8 * self.speed + 0.2 * v

    # ---------------- 决策：在前向模型里推几种做法 ----------------
    def hit(self, plan, obs, airborne_for):
        """按这个做法往后推：撞上返回 (几秒后撞, 当时在不在往上跳)；撞不上返回 (None, 离障碍最近多少像素)。"""
        v = self.speed or 300.0
        closest = 1e9
        for k in range(int(HORIZON / DT)):
            t = k * DT
            if airborne_for is not None:                          # 已经在空中：照弧线落下来
                s, crouching = airborne_for + t, False
            elif plan[0] == "jump":
                s, crouching = t - plan[1] - self.latency, False
            else:
                s, crouching = -1, plan[0] == "crouch" and t >= self.latency
            lift = self.lift_at(s)
            h = self.crouch_h if (crouching and lift == 0 and self.crouch_h) else self.me_h
            mx0, mx1 = self.me_x + PAD, self.me_x + self.me_w - PAD
            my1 = self.ground - lift - PAD
            my0 = my1 - h + 2 * PAD
            for x, y, w, oh in obs:
                ox0, ox1 = x - v * t + PAD, x + w - v * t - PAD
                if ox1 < mx0 - 2:
                    continue
                gap_x = max(ox0 - mx1, mx0 - ox1, 0)
                gap_y = max(y + PAD - my1, my0 - (y + oh - PAD), 0)
                if gap_x <= 0 and gap_y <= 0:
                    rising = 0 <= s < self.air_time / 2
                    return t, rising
                if gap_x <= 0:
                    closest = min(closest, gap_y)
        return None, closest

    def decide(self, obs, airborne_for):
        if airborne_for is not None or not obs:
            return "none"
        plans = [("none", 0)] + [("jump", d) for d in np.arange(0, 0.6, 0.03)]
        if self.crouch_h:
            plans.append(("crouch", 0))
        cost = getattr(self, "cost", {})
        scored = []
        for p in plans:                                           # 每种做法：会撞上哪些、加起来多严重
            hurt, first, clear = 0, None, 1e9
            for o in obs:
                t, extra = self.hit(p, [o], None)
                if t is not None:
                    hurt += cost.get(o, 100)
                    first = t if first is None else min(first, t)
                else:
                    clear = min(clear, extra)
            scored.append((p, hurt, first, clear))
        least = min(h for _, h, _, _ in scored)
        best = [x for x in scored if x[1] == least]
        if any(p[0] == "none" for p, _, _, _ in best):
            return "none"                                         # 一样好就先不动
        if least == 0:
            p = max(best, key=lambda x: x[3])[0]                  # 都躲得开：离障碍最远的那种
        else:
            p = max(best, key=lambda x: x[2] or 0)[0]             # 躲不全：伤害最轻里撞得最晚的
        return "jump" if p[0] == "jump" and p[1] < 0.03 else ("crouch" if p[0] == "crouch" else "none")

    # ---------------- 一局 ----------------
    def play_round(self):
        prev_obs, prev_t, still_since, last_f, prev_bs, prev_f = None, None, None, None, [], None
        jumped_at, crouching, jumps, t0 = None, False, 0, time.time()
        self.speed_hist = []
        if getattr(self, "start_speed", None):
            self.speed = self.start_speed          # 每局重开都从慢的开始：别沿用上一局最后的快速度（会跳早）
        last_hit = None
        moved = getattr(self.frames, "changes", 0)
        while True:
            self.frames.holding = jumped_at is not None     # 在空中：视口先别重新对位，落地再换
            f, t = self.frame()
            if f is None:
                continue
            if getattr(self.frames, "changes", 0) != moved:  # 窗口变了、换了区域：和上一帧比没意义
                moved = self.frames.changes
                prev_obs, prev_t, still_since, last_f, prev_bs, prev_f = None, None, None, None, [], None
            if last_f is not None and changed(last_f, f) < STILL_PX:
                still_since = still_since or time.time()
                if time.time() - still_since > DEAD_STILL:
                    if self.covered() >= 0.9:             # 画面停住是因为窗口被挡住了（浏览器暂停了它）：不是死了，不记账
                        self.paused = getattr(self, "paused", 0) + 1
                        self.say("  画面停住了：游戏窗口被挡住，浏览器暂停了它，不算死；等它露出来接着玩")
                        if not self.wait_visible():
                            self.fake_end = True
                            break
                        still_since, jumped_at, self.trace, self.mem.pending = None, None, [], {}
                        t0 += 0                            # 活了多久照算（暂停那段不扣也不加，这只是测试环境的问题）
                        continue
                    break
                continue
            still_since, last_f = None, f
            _t = time.perf_counter()
            self._frame = f
            self.frame_t = t                                      # 这一帧什么时候拍的（算画面年龄）
            bs = self.blobs(f)
            me = self.me_box(bs)
            airborne_now = me is not None and me[1] + me[3] < self.ground - 6
            cands = self.obstacles(bs, me, prev_bs) if self.speed else []
            self.mem.sync()
            obs = self.threats(f, cands)
            self.mem.note_background(f, getattr(self, "background_cands", []))
            self.mem.contact(cands, me, airborne_now)
            prev_bs = bs
            if prev_t is not None:
                self.ground_speed(prev_f, f, t - prev_t)
                if self.speed:
                    self.speed_hist = (getattr(self, "speed_hist", []) + [(t, self.speed)])[-180:]
                if not getattr(self, "start_speed", None) and self.speed and time.time() - t0 > 0.5:
                    self.start_speed = self.speed      # 第一局开头量到的：之后每局开头都从这个开始
            prev_obs, prev_t, prev_f = obs, t, f
            airborne = None
            if jumped_at is not None:
                airborne = time.time() - jumped_at - self.latency
                ok_me = me is not None and me[2] <= 1.3 * self.me_w
                if ok_me:                                         # 每跳一次都顺便量自己的弧线：这一刻离地多高
                    self.cur_arc.append((airborne, float(self.ground - (me[1] + me[3]))))
                landed = ok_me and airborne > 0.12 and self.ground - (me[1] + me[3]) <= 2
                if landed or airborne > self.air_time + 0.08:     # 看到落地了就算；和别的东西连成一块看不到时，过了量出的在空中时间也算
                    self.update_arc(self.cur_arc)
                    jumped_at, airborne = None, None
                elif airborne < 0:
                    airborne = 0.0
            if obs:
                last_hit = (obs[0], airborne)
            self.check_jump(cands, time.time())
            _t1 = time.perf_counter()
            a = self.decide_ttc(obs, airborne)
            _t2 = time.perf_counter()
            self.prof = getattr(self, "prof", []) + [((_t1 - _t) * 1000, (_t2 - _t1) * 1000, (time.time() - t) * 1000 if t else 0)]
            self.trace = (getattr(self, "trace", []) + [(f, me, list(obs), airborne, a, self.speed, time.time())])[-40:]
            if time.time() - getattr(self, "_shown", 0) > 1 / 30 and self.frames.latest()[1] <= t:   # 30 帧/秒；有新画面等着就先不画
                self._shown = time.time()
                self.show(f, me, obs, airborne, a, self.round_no, time.time() - t0)
            if a == "jump":
                if crouching:
                    self.win.key_up(self.crouch)
                    crouching = False
                self.win.key(self.jump)
                jumped_at, jumps = time.time(), jumps + 1
                self.cur_arc = []
                tgt = self.target(obs)
                if tgt and self.speed:                             # 记下为了躲谁跳的、预测它什么时候从我正中间经过
                    pred = (tgt[0] + tgt[2] / 2 - (self.me_x + self.me_w / 2)) / self.speed
                    self.watch = (jumped_at, tgt, pred)
                    self.watch_band = self.band()
                    note = getattr(self, "plan_note", None)          # 起跳时算的：安全那段多长、它经过要多久
                    self.watch_tol = (max(0.005, ((note[2][1] - note[2][0]) - (note[1] - note[0])) / 2) if note else None)
                    self.watch_info = {"w": int(tgt[2]), "h": int(tgt[3]), "group": tgt[2] > 1.6 * self.me_w}
                else:
                    self.watch = None
            elif a == "crouch" and not crouching:
                self.win.key_down(self.crouch)
                crouching = True
            elif a != "crouch" and crouching:
                self.win.key_up(self.crouch)
                crouching = False
        if crouching:
            self.win.key_up(self.crouch)
        sh = getattr(self, "shows", [])
        if sh:
            self.say(f"  调试窗口：每秒刷 {len(sh) / max(0.1, time.time() - t0):.0f} 帧，每次画 {np.median(sh) * 1000:.1f} 毫秒")
        self.shows = []
        je = getattr(self, "jump_errs", [])
        if je:
            bs = getattr(self, "biases", {})
            self.say(f"  这一局学了 {len(je)} 回：实际比预测 中位 {np.median(je) * 1000:+.0f} 毫秒（正 = 来得晚）；起跳修正 慢 / 中 / 快 = "
                     + " / ".join(f"{bs[k] * 1000:+.0f}" if k in bs else "—" for k in ("0", "1", "2")) + " 毫秒")
        sc = getattr(self, "jump_scores", [])
        if sc:
            self.say(f"  准度分：这一局平均 {np.mean(sc):.0f} 分（{len(sc)} 跳，最低 {min(sc):.0f}）")
        rows = getattr(self, "jump_rows", [])
        if rows:
            import json
            import os
            with open(os.path.join(TMP, "runner-jumps.jsonl"), "a") as fh:
                for r in rows:
                    fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        self.jump_errs, self.jump_scores, self.jump_rows = [], [], []
        self.say(f"  量到的跳跃：在空中 {self.air_time:.2f} 秒，最高 {self.top:.0f} 像素，按键延迟 {self.latency * 1000:.0f} 毫秒（最近 {len(getattr(self, 'arcs', []))} 跳）")
        pr = np.array(getattr(self, "prof", []) or [[0, 0, 0]])
        self.say(f"  每帧：看画面 {np.median(pr[:, 0]):.1f} 毫秒，决定 中位 {np.median(pr[:, 1]):.1f} / 最慢一成 {np.percentile(pr[:, 1], 90):.1f} 毫秒")
        self.prof = []
        if getattr(self, "fake_end", False):    # 窗口一直被挡着才停的：不是死了，什么都不记
            self.fake_end = False
            self.mem.pending, self.trace = {}, []
        else:
            self.mem.died()                  # 先找是谁害死我的（要用死前那几帧），再存图（存完会清掉）
        self.dump_death()
        self.mem.flush()
        alive = time.time() - t0 - DEAD_STILL
        how = "在地上撞的"
        if last_hit and last_hit[1] is not None:
            how = "往上跳的时候撞的（跳晚了）" if last_hit[1] < self.air_time / 2 else "往下落的时候撞的（跳早了）"
        return alive, jumps, how, last_f

    def annotate(self, f, me, obs, air, a):
        """画上认出的我（绿）、障碍（红）、地面线（橙）、速度和决定。调试窗口和输了以后存的图都用它。"""
        img = f.copy()
        if me:
            x, y, w, h = me
            cv2.rectangle(img, (x, y), (x + w, y + h), (0, 255, 0), 2)
        for x, y, w, h in obs:
            cv2.rectangle(img, (x, y), (x + w, y + h), (255, 40, 40), 2)
        if getattr(self, "floor", None) is not None:
            cv2.line(img, (0, self.floor), (img.shape[1], self.floor), (255, 160, 0), 1)
        cv2.putText(img, f"{a}  air={'-' if air is None else f'{air:.2f}'}  v={self.speed or 0:.0f}px/s", (5, 15), 0, 0.45, (255, 255, 0), 1)
        return img

    def show(self, f, me, obs, air, a, rnd, alive):
        """调试窗口：和贪吃蛇那个一样，左边游戏画面加标注（每帧都画，约 60 帧/秒），右边日志（画汉字慢，半秒重画一次）。
        只在单独调试（RP_SHOW=1）时开：工作室里开窗口会把你的全屏顶掉。"""
        from . import renderer
        if not renderer.SHOW:
            return
        try:
            game = self.annotate(f, me, obs, air, a)
            panel = getattr(self, "_panel", None)
            if panel is None or panel.shape[0] < game.shape[0] or time.time() - getattr(self, "_panel_t", 0) > 0.5:
                lines = [f"{self.win.program}  横版  第 {rnd} 局  活了 {alive:.1f} 秒",
                         f"起跳修正 {self.bias * 1000:+.0f} 毫秒（补速度、延迟量偏的那一点）",
                         f"我 {self.me_w}x{self.me_h}  跳 {self.top:.0f} 像素  在空中 {self.air_time:.2f} 秒",
                         f"障碍 {len(obs)} 个  地面速度 {self.speed or 0:.0f} 像素/秒",
                         f"准度分：这一局平均 {np.mean(getattr(self, 'jump_scores', []) or [0]):.0f}（{len(getattr(self, 'jump_scores', []))} 跳）", ""]
                self._panel = panel = renderer.with_log_panel(np.zeros_like(game), lines + self.a.log[-16:], 1)
                self._panel_t = time.time()
            out = panel.copy()
            out[:game.shape[0], :game.shape[1]] = game              # 左边每帧换成最新的游戏画面
            t_show = time.perf_counter()
            k = 0.6 if getattr(self, "box", (0, 0, 900, 0))[2] - getattr(self, "box", (0, 0, 900, 0))[0] < 1000 else 0.4
            out = cv2.resize(out, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)   # 大的游戏画面缩得更小，免得挡住太多
            name = "真实游戏 + 本地模型"
            renderer.show(out, name)
            if not getattr(self, "_placed", False):              # 放在游戏窗口旁边，别挡住它：被完全挡住时浏览器会停止刷新，游戏也跟着停
                self._placed = True
                try:
                    import Quartz
                    gb = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, self.win.wid)[0]["kCGWindowBounds"]
                    from AppKit import NSScreen
                    sw, sh = NSScreen.mainScreen().frame().size.width, NSScreen.mainScreen().frame().size.height
                    x = int(gb["X"] + gb["Width"] + 10)
                    y = int(gb["Y"])
                    if x + out.shape[1] > sw:                    # 右边放不下：放到下面，再放不下就放到屏幕右下角（只挡游戏窗口一角）
                        x, y = int(gb["X"]), int(gb["Y"] + gb["Height"] + 10)
                        if y + out.shape[0] > sh:
                            x, y = int(sw - out.shape[1] - 12), int(sh - out.shape[0] - 40)
                    cv2.moveWindow(name, x, y)
                    cv2.setWindowProperty(name, cv2.WND_PROP_TOPMOST, 1)   # 一直浮在最上面：程序把浏览器切到前面点按钮时也不会被盖住
                except Exception:
                    pass
            cv2.waitKey(1)
            self.shows = getattr(self, "shows", []) + [time.perf_counter() - t_show]
        except Exception:
            pass

    def dump_death(self):
        """输之前那几帧：画上认出的我（绿）、障碍（红）、当时的决定，存到 tmp/runner-death-N/。"""
        import os
        tr = getattr(self, "trace", [])[-12:]
        if not tr:
            return
        self.deaths = getattr(self, "deaths", 0) + 1
        d = os.path.join(TMP, f"runner-death-{self.deaths}")
        os.makedirs(d, exist_ok=True)
        lines = []
        t_end = tr[-1][-1]
        for i, (f, me, obs, air, a, v, t) in enumerate(tr):
            img = self.annotate(f, me, obs, air, a)
            cv2.putText(img, f"{t - t_end:+.2f}s", (5, 32), 0, 0.45, (255, 255, 0), 1)
            cv2.imwrite(os.path.join(d, f"{i:02d}.png"), img[:, :, ::-1])
            lines.append(f"{t - t_end:+.2f}s 我={me} 障碍={obs} 在空中={air} 决定={a} 速度={v}")
        open(os.path.join(d, "steps.txt"), "w").write("\n".join(lines))
        self.trace = []

    def clear_window(self, height):
        """跳起来以后，脚比这么高的东西还高的那一段时间 (t0, t1)（从按键算起，含延迟）。照量出来的弧线，不写死。"""
        need = height + 6
        ts = [t for t, lift in self.arc if lift >= need]
        if not ts:
            return None
        return self.latency + ts[0], self.latency + ts[-1]

    def decide_ttc(self, obs, airborne):
        """起跳点按距离算：跳一次在地上飞过的一段 = 速度 × 「脚比它高」的那段时间；让要躲的（挨得近的几棵合成一组）
        整个落在这一段的正中间。落地点会踩在它身上的时候不跳，等到能整个飞过去再跳。
        从头顶以下、蹲下躲得过的高度飞来的就蹲；更高的不管。self.bias 补速度、延迟量偏的那一点（每跳一次学一次）。"""
        if airborne is not None or not obs or not self.speed:
            return "none"
        gs = self.groups(obs)
        if not gs:
            return "none"
        x, y, w, h = gs[0]
        bottom = y + h
        if bottom < self.ground - self.me_h:
            return "none"                                     # 比我头还高：碰不着
        high = self.crouch_h and bottom < self.ground - self.crouch_h - 2   # 蹲下就躲得过的高度
        age = max(0.0, time.monotonic() - getattr(self, "frame_t", time.monotonic()))   # 这一帧拍下到现在过了多久
        v = self.speed_ahead(age + self.latency + 0.15)    # 速度在涨：按趋势推到起跳、越过那一刻
        x = x - v * age                                    # 障碍物此刻真正在哪（画面有「年龄」）
        t_in, t_out = (x - (self.me_x + self.me_w)) / v, (x + w - self.me_x) / v   # 它从碰到我脚尖到离开我脚跟
        if high:
            return "crouch" if t_in <= self.latency + 0.05 else "none"
        win = self.clear_window(self.ground - y)
        if win is None:
            win = (self.latency + 0.1 * self.air_time, self.latency + 0.6 * self.air_time)   # 太高跳不过：尽量
        wait = (t_in + t_out) / 2 - (win[0] + win[1]) / 2 - self.band_bias()   # 再过多久起跳，它正好在安全那段的正中间
        self.plan_note = (t_in, t_out, win)
        return "jump" if wait <= 0.008 else "none"

    def speed_ahead(self, dt):
        """速度往前预测 dt 秒：看最近 3 秒速度怎么涨（直线拟合），只往快里推（游戏一般越跑越快）。"""
        hist = getattr(self, "speed_hist", [])
        if len(hist) < 10:
            return self.speed
        ts, vs = np.array([h[0] for h in hist]), np.array([h[1] for h in hist])
        a = float(np.polyfit(ts - ts[-1], vs, 1)[0])
        return self.speed + max(0.0, a) * dt

    def band(self, v=None):
        """按速度分三档（相对开局的速度，不写死像素）：慢 / 中 / 快。"""
        v = v or self.speed or 0
        base = getattr(self, "start_speed", None) or v or 1
        r = v / base
        return 0 if r < 1.3 else 1 if r < 1.8 else 2

    def band_bias(self, v=None):
        """这一档的起跳修正：慢的时候学到的不拿去管快的。这一档还没学过就用总的。"""
        b = getattr(self, "biases", {}).get(str(self.band(v)))
        return self.bias if b is None else b

    def target(self, obs):
        gs = self.groups(obs) if self.speed else []
        return gs[0] if gs else None

    def check_jump(self, cands, now):
        """每跳一次都学一次：起跳时预测「它正中间什么时候经过我正中间」，实际看到的早还是晚——这个差就是速度、
        延迟量偏的那一点，self.bias 慢慢往它靠（实际来得晚 = 该晚点跳）。"""
        w = getattr(self, "watch", None)
        if not w:
            return
        t_press, (x, y, bw, bh), pred = w
        if now - t_press > 1.5:
            self.watch = None
            return
        mid = self.me_x + self.me_w / 2
        near = [c for c in cands if c[0] <= x + 5 and abs(c[1] + c[3] - (y + bh)) < 12]
        if not near:
            self.watch = None
            return
        c = min(near, key=lambda c: abs(c[0] - (x - (now - t_press) * self.speed)))
        if c[0] + c[2] / 2 > mid:
            return
        err = (now - t_press) - pred                          # >0：它比预测来得晚
        if abs(err) < 0.25:
            self.bias = 0.8 * self.bias + 0.2 * (-err)
            bs = self.__dict__.setdefault("biases", {})
            k = str(getattr(self, "watch_band", self.band()))
            bs[k] = 0.8 * bs.get(k, self.bias) + 0.2 * (-err)   # 按起跳时那一档的速度记
            self.jump_errs = getattr(self, "jump_errs", []) + [err]
            tol = getattr(self, "watch_tol", None)
            score = max(0.0, 100 * (1 - abs(err) / tol)) if tol else None   # 准度分：正中间 100，偏到安全区边上 0
            if score is not None:
                self.jump_scores = getattr(self, "jump_scores", []) + [score]
            self.jump_rows = getattr(self, "jump_rows", []) + [dict(
                getattr(self, "watch_info", {}), round=getattr(self, "round_no", 0), speed=round(self.speed or 0),
                band=getattr(self, "watch_band", None), err_ms=round(err * 1000, 1),
                tol_ms=round(tol * 1000, 1) if tol else None, score=round(score) if score is not None else None,
                latency_ms=round(self.latency * 1000, 1), bias_ms=round(self.band_bias() * 1000, 1))]
        self.watch = None

    def learn(self, how):
        """输了以后调门槛：落下来时撞上 = 跳早了 → 门槛调小（晚点跳）；起跳时撞上、在地上撞上 = 跳晚了 → 调大。
        步子越来越小，慢慢定下来。"""
        k = getattr(self, "learned", 0)
        step = max(0.01, 0.04 * 0.85 ** k)
        old = self.when
        if "跳早" in how:
            self.when = max(0.05, self.when - step)
        else:
            self.when += step
        self.learned = k + 1
        self.say(f"  学：{how} → 起跳门槛 {old:.2f} → {self.when:.2f} 秒")

    def skill_path(self):
        return KNOW / f"{self.win.program}.runner.json"

    def load_skill(self):
        """上次学到的起跳门槛：接着用，接着调。"""
        import json
        p = self.skill_path()
        if p.exists():
            k = json.loads(p.read_text())
            self.when, self.learned, self.bias = k.get("when"), k.get("learned", 0), k.get("bias", 0.0)
            self.biases = k.get("biases", {})
            self.say(f"跑酷：接着上次学到的，起跳修正 {self.bias * 1000:+.0f} 毫秒")
            return k
        return {"when": self.when, "learned": 0, "rounds": []}

    def save_skill(self, alive, score):
        import json
        import re
        nums = [int(x) for x in re.findall(r"\d{3,}", score or "")]
        self.skill.setdefault("rounds", []).append({"at": time.strftime("%m-%d %H:%M"), "alive": round(alive, 1),
                                                     "score": nums[-1] if nums else None, "when": round(self.when, 3)})
        self.skill.update(when=self.when, learned=getattr(self, "learned", 0), bias=self.bias, biases=getattr(self, "biases", {}))
        p = self.skill_path()
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps(self.skill, ensure_ascii=False, indent=1))

    def read_score(self, f):
        try:
            txt = " ".join(b.text for b in self.a.ocr.read(f))
        except Exception:
            return ""
        return txt[:60]

    def discover_keys(self):
        """验证模型说的键（共用的 affordance：假设 → 验证 → 修正）：先只按它说到的键，看「我」是不是真那样动；
        说错的再在常用键里找真有这个效果的，改用它。量过的存进这个游戏的键位表，下次不再按。
        弹起来最高的当跳键、按住变矮的当蹲键；都没量出来就还用模型猜的。"""
        path = KNOW / f"{self.win.program}.bindings.json"
        known = affordance.load(path)
        claims = [affordance.Claim(self.jump, "up")] if self.jump else []
        claims += [affordance.Claim(k, d) for d, k in self.move_keys.items()
                   if d in affordance.WANTS and k in env.KEYCODE and affordance.Claim(k, d) not in claims]
        others = [k for k in affordance.candidates([]) if k in env.KEYCODE]
        disc = affordance.Discovery(self.frame, lambda f: [(b, None) for b in self.blobs(f)], self.press,
                                    self.win.key_down, self.win.key_up, say=self.say,
                                    revive=lambda: self.wait_moving(8))
        disc.dump_dir = str(TMP / "keys")  # 每一下按键的轨迹：量错了照着查
        table, verdicts = disc.verify(claims, others, known)
        for v in verdicts:
            self.say(f"跑酷：{v.words()}")
        if table != known:
            affordance.save(path, table, verdicts)
        jump, j = affordance.pick(table, "impulse")
        crouch, c = affordance.pick(table, "shrink")
        if jump and j is not None:
            self.jump = jump
            self.say(f"跑酷：按一下「{jump}」{j.words()}，当跳键")
        if crouch and c is not None:
            self.crouch = crouch
            self.say(f"跑酷：按住「{crouch}」{c.words()}，当蹲键")
        elif self.crouch and table.get(self.crouch, {}).get("hold") is not None \
                and table[self.crouch]["hold"].kind == "none":
            self.say(f"跑酷：按住「{self.crouch}」没反应，这个游戏不能蹲")
            self.crouch = None

    def meet_me(self):
        """认出我、量出跳跃；框区域时可能已经撞了，这时按跳键是重开不是跳，多试几次。"""
        for _ in range(3):
            if self.find_me():
                return True
            self.say("  按跳键没看到谁往上动（多半刚撞了、按的是重开），等一下再试")
            time.sleep(1.0)
        self.say("跑酷：按跳键没看到谁往上动，认不出我")
        return False

    def run(self, rounds=3):
        if not self.wait_visible():                    # 一开始就要露出来：被挡住时浏览器会暂停它，框区域、认我都会失败
            self.say("跑酷：游戏窗口一直被挡着，没法开始")
            return []
        self.wait_moving()
        if not self.start_stream():
            self.say("跑酷：画面上没找到在动的地方，没法开始")
            return []
        self.discover_keys()
        if not self.meet_me():
            return []
        self.warm_speed()
        self.mem = ThingMemory(self)
        self.mem.sync(force=True)
        if self.mem.on:
            self.mem.merge_same_names()
        self.skill = self.load_skill()
        results = []
        for r in range(rounds):
            self.round_no = r + 1
            if not self.wait_visible():
                self.say("跑酷：游戏窗口一直被挡着，不玩了")
                break
            self.a.hook(start=r + 1)
            alive, jumps, how, last = self.play_round()
            self.a.hook(round=r + 1, score=round(alive), unit="秒")   # 跑酷按坚持了多久算：画面上的分数认不准
            score = self.read_score(last) if last is not None else ""
            self.say(f"第 {r + 1} 局结束：活了 {alive:.1f} 秒，跳了 {jumps} 次，{how}；起跳修正 {self.bias * 1000:+.0f} 毫秒；"
                     f"障碍速度 {self.speed or 0:.0f} 像素/秒；画面上的字：{score}")
            results.append(alive)
            # 门槛只靠「每跳一次学一次」（check_jump）：死的时候猜「跳早 / 跳晚」不准，会把门槛往一边推
            self.save_skill(alive, score)
            if r + 1 < rounds:
                time.sleep(0.6)
                self.press(self.restart)
                time.sleep(0.4)
                f1, _ = self.frame(0.2)
                time.sleep(0.3)
                f2, _ = self.frame(0.2)
                if f1 is not None and f2 is not None and changed(f1, f2) < STILL_PX and self.restart != self.jump:
                    self.press(self.jump)                 # 说的重来键没反应：跳键在这类游戏里常常也是重来
                    time.sleep(0.4)
                    f1, _ = self.frame(0.2)
                    time.sleep(0.3)
                    f2, _ = self.frame(0.2)
                if f1 is not None and f2 is not None and changed(f1, f2) < STILL_PX:
                    self.click_start()                    # 键盘都没反应：找「重来」按钮点
        self.frames.stop()
        return results



from .paths import KNOW, TMP  # 和 studio 共用：记忆窗口「画面上的东西」看得到、改得了


