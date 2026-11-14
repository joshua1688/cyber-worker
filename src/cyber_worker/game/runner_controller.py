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

from . import env, view

FG = 60              # 和背景差多少算前景
STILL_PX = 30        # 两帧之间变了的像素少于这个算「没动」
DEAD_STILL = 0.5     # 画面停住这么多秒 = 这局结束了
HORIZON = 1.4        # 往前推几秒
DT = 1 / 60
PAD = 3              # 包围盒往里缩几像素（像素画的角是空的）


HARM_COST = {"一碰就死": 100, "掉血": 10, "挡路": 3, "没事": 0}   # 躲不开所有东西时，先保伤害程度高的


def changed(a, b):
    return int((np.abs(a.astype(np.int16) - b.astype(np.int16)).sum(2) > FG).sum())


class RunnerController:
    def __init__(self, agent):
        self.a, self.win, self.say = agent, agent.win, agent.say
        info = agent.info or {}
        mk, ok = info.get("move_keys") or {}, info.get("other_keys") or {}
        known = set(env.KEYCODE)
        pick = lambda *xs: next((x.lower() for x in xs if x and x.lower() in known), None)
        self.jump = pick(ok.get("跳"), mk.get("up"), "space")
        self.crouch = pick(mk.get("down"), "down")
        self.restart = pick(ok.get("重来"), self.jump)
        self.latency = 0.05          # 按键到画面有反应（秒），实测后更新
        self.when = None             # （旧的起跳门槛，留着兼容记录）
        self.bias = 0.0              # 速度、延迟量偏的那一点（秒）：每跳一次学一次
        self.speed = None            # 障碍朝我过来多快（像素 / 秒）

    # ---------------- 画面 ----------------
    def motion_box(self, tries=3):
        """游戏区域：按一下跳键让游戏动起来，看窗口里哪里一直在动就框哪里（白底、黑底的网页游戏都管用）。
        只在画面真在动的那些帧里算；动的帧太少（一开局就撞了）就再按一下重来。"""
        whole = env.stream(self.win, fps=30)          # 整个窗口的持续画面：一张张截太慢（0.2 秒一张），凑不够帧
        try:
            return self._motion_box(whole, tries)
        finally:
            whole.stop()

    def _motion_box(self, whole, tries):
        for _ in range(tries):
            self.win.key(self.jump)
            frames, seen = [], 0.0
            t = time.time()
            while time.time() - t < 1.6:
                f, ts = whole.newer(seen, 0.2)
                if f is not None and ts > seen:
                    frames.append(f)
                    seen = ts
            moved = np.zeros(frames[0].shape[:2], np.int32)
            active = 0
            for a, b in zip(frames, frames[1:]):
                d = np.abs(a.astype(np.int16) - b.astype(np.int16)).sum(2) > FG
                if d.sum() > STILL_PX:
                    moved += d
                    active += 1
            if active < 8:
                time.sleep(0.5)
                continue
            busy = (moved >= 0.3 * active).astype(np.uint8)            # 一直在动的地方（滚动的地面）；偶尔变一下的不算
            busy = cv2.dilate(busy, np.ones((25, 25), np.uint8))         # 连成片：同一个游戏里的地面、障碍、我
            k, _, st, _ = cv2.connectedComponentsWithStats(busy)
            if k <= 1:
                continue
            j = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))             # 最大的那一片；标签上转圈的小图标这种零星的不算
            x0, y0, w0, h0 = (int(v) for v in st[j, :4])
            H, W = frames[0].shape[:2]
            if w0 < 0.3 * W:
                continue
            return (max(0, x0 - 20), max(0, y0 - max(60, h0)), min(W, x0 + w0 + 20), min(H, y0 + h0 + 30))
        return None

    def collect(self, seconds=1.6):
        """按一下跳键让游戏动起来，拿这一段整个窗口的画面（持续推流，一张张截太慢）。"""
        whole = env.stream(self.win, fps=30)
        try:
            self.press(self.jump)
            frames, seen, t = [], 0.0, time.time()
            while time.time() - t < seconds:
                f, ts = whole.newer(seen, 0.2)
                if f is not None and ts > seen:
                    frames.append(f)
                    seen = ts
            return frames
        finally:
            whole.stop()

    def covered(self):
        """游戏窗口被别的窗口盖住了多少（0–1）。浏览器窗口被整个挡住时会暂停刷新，游戏也跟着停。"""
        import Quartz
        wins = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0)
        me = next((w for w in wins if w["kCGWindowNumber"] == self.win.wid), None)
        if me is None:
            return 1.0
        b = me["kCGWindowBounds"]
        gx, gy, gw, gh = int(b["X"]), int(b["Y"]), int(b["Width"]), int(b["Height"])
        mask = np.zeros((max(1, gh // 4), max(1, gw // 4)), bool)
        for w in wins:                                   # 列表从前往后：排在游戏窗口前面的才挡得住它
            if w["kCGWindowNumber"] == self.win.wid:
                break
            if w.get("kCGWindowLayer") != 0 or w.get("kCGWindowAlpha", 1) < 0.5:
                continue
            o = w["kCGWindowBounds"]
            x0, y0 = max(0, (int(o["X"]) - gx) // 4), max(0, (int(o["Y"]) - gy) // 4)
            x1, y1 = min(mask.shape[1], (int(o["X"] + o["Width"]) - gx) // 4), min(mask.shape[0], (int(o["Y"] + o["Height"]) - gy) // 4)
            if x1 > x0 and y1 > y0:
                mask[y0:y1, x0:x1] = True
        return float(mask.mean())

    def wait_visible(self):
        """被挡住了就先停下等着（浏览器会暂停被挡住的窗口，接着玩只会白死）。"""
        told = False
        for _ in range(120):
            if self.covered() >= 0.95:
                self.win.ensure_front()                  # 先自己把游戏窗口提到同一个程序的别的窗口上面
                time.sleep(0.3)
            if self.covered() < 0.95:
                if told:
                    self.say("  游戏窗口露出来了，接着玩")
                return True
            if not told:
                self.say("  游戏窗口被别的窗口整个挡住了（浏览器会暂停它）：先停下，等它露出来")
                told = True
            time.sleep(1.0)
        return False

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
        area = getattr(self.a, "llm_box", None) or getattr(self, "box", None)   # 只在游戏区域里找：别点到网页上别的「开始」、广告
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
        self.frames = env.stream(self.win, rect=self.box, fps=60)
        self.t_seen = 0.0
        self.bg, self.bg_at = None, 0
        return True

    def frame(self, timeout=0.1):
        f, t = self.frames.newer(self.t_seen, timeout)
        self.t_seen = t
        return f, t

    def background(self, f):
        """背景色：四条边上最多的颜色。只抽一部分点、压成一个整数再数，每帧都算也不费时间。"""
        edge = np.concatenate([f[0, ::4], f[-1, ::4], f[::4, 0], f[::4, -1]]).reshape(-1, 3).astype(np.int32)
        code = (edge[:, 0] << 16) | (edge[:, 1] << 8) | edge[:, 2]
        v, n = np.unique(code, return_counts=True)
        c = int(v[n.argmax()])
        return np.array([(c >> 16) & 255, (c >> 8) & 255, c & 255], np.int16)

    def blobs(self, f):
        self.bg_prev = getattr(self, "bg", None)
        self.bg = self.background(f)              # 每一帧都重认：日夜切换有一段渐变，隔几十帧才认一次会跟不上（闭着眼跑）
        self.bg_at += 1
        m = (np.abs(f.astype(np.int16) - self.bg).sum(2) > FG).astype(np.uint8)
        line = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((1, max(20, f.shape[1] // 4)), np.uint8))
        m &= 1 - line                       # 抹掉横贯画面的长横线（地面线）：站在上面的我和障碍才分得开
        rows = np.nonzero(line.sum(1) > f.shape[1] // 4)[0]
        if len(rows) and getattr(self, "ground", None) is not None:   # 地面线 = 我脚下附近的那条（框顶上的分界线不算）
            near = rows[np.abs(rows - self.ground) <= 0.5 * self.me_h]
            if len(near):
                self.floor = int(near.min())     # 它下面的是地面的花纹，碰不到
        m = cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=2)       # 仙人掌、恐龙这种像素画连成一块
        k, _, st, _ = cv2.connectedComponentsWithStats(m)
        W = f.shape[1]
        out = []
        for i in range(1, k):
            x, y, w, h, a = st[i]
            if a < 30 or w > 0.5 * W or h <= 4:                          # 太小的杂点、横贯画面的地面线、地上的碎石
                continue
            out.append((int(x), int(y), int(w), int(h)))
        return out

    # ---------------- 认「我」、量前向模型 ----------------
    def find_me(self):
        """按跳键：往上动得最多的那一块是我。顺便量出跳跃弧线和延迟。"""
        time.sleep(0.8)                            # 先等上一跳落地（框区域时按过跳键）：在空中按跳没反应，量出来的延迟会大好几倍
        f0, _ = self.frame(0.3)
        before = self.blobs(f0)
        H = f0.shape[0]
        left = [b for b in before if b[0] < 0.45 * f0.shape[1] and b[2] >= 12 and b[3] >= 12]   # 我得有个样子：太小的是星星、碎石
        if not left:
            return False
        t_press = time.time()
        if not self.press(self.jump):
            return False
        track = {i: [] for i in range(len(left))}
        while time.time() - t_press < 1.5:
            f, t = self.frame()
            now = self.blobs(f)
            for i, b in enumerate(left):          # 每一块：同一列附近、最像它的那块现在在哪
                near = [c for c in now if abs(c[0] - b[0]) < 15 and abs(c[2] - b[2]) < 20]
                if near:
                    c = min(near, key=lambda c: abs(c[1] - b[1]))
                    lift = b[1] + b[3] - (c[1] + c[3])                   # 离原来的底边抬高了多少
                    last = track[i][-1][1] if track[i] else 0
                    if abs(lift - last) < 0.25 * H:                       # 连贯地动：一帧跳一大截的是对错了块
                        track[i].append((time.time() - t_press, lift))
        best = max(track, key=lambda i: max([lift for _, lift in track[i]] or [0]))
        arc = track[best]
        top = max([lift for _, lift in arc] or [0])
        if top < 15:
            return False
        x, y, w, h = left[best]
        self.me_x, self.me_w, self.me_h, self.ground = x, w, h, y + h
        up = [t for t, lift in arc if lift > 3]
        self.latency = up[0] if up else 0.05
        if not 0.0 < self.latency < 0.1:               # 不合常理（一般几十毫秒）：先按 40 毫秒，跳几次自己校准
            self.say(f"  开局量的按键延迟 {self.latency * 1000:.0f} 毫秒不可信，先按 40 毫秒，跳几次再校准")
            self.latency = 0.04
        air = [(t - self.latency, lift) for t, lift in arc if t >= self.latency]
        end = next((i for i, (t, lift) in enumerate(air) if i > 2 and lift <= 2), len(air))
        self.arc = air[:end]                   # (起跳后几秒, 离地多高)
        self.air_time = self.arc[-1][0] if self.arc else 0.5
        self.top = top
        if self.when is None:
            self.when = self.latency + self.air_time / 2          # 起步估计：延迟 + 半个跳跃（落在障碍正上方时离地最高）
        self.say(f"跑酷：按「{self.jump}」往上动的那一块是我（{w}×{h} 像素），跳 {top:.0f} 像素高、"
                 f"在空中 {self.air_time:.2f} 秒，按键到画面反应 {self.latency * 1000:.0f} 毫秒")
        time.sleep(0.2)
        self.crouch_h = None
        if self.crouch:                          # 按住蹲键：我变矮了就是能蹲，量出蹲下多高
            self.win.key_down(self.crouch)
            time.sleep(0.25)
            f, _ = self.frame()
            me = self.me_box(self.blobs(f))
            self.win.key_up(self.crouch)
            if me and me[3] < 0.8 * self.me_h:
                self.crouch_h = me[3]
                self.say(f"跑酷：按住「{self.crouch}」能蹲，蹲下 {self.crouch_h} 像素高")
        return True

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

    def me_box(self, bs):
        """我在哪：在我这一列、而且大小像我（宽差不多，高在蹲下和站着之间）。跳在半空时脚下的仙人掌也在这一列，
        只看位置会把它当成我。大小对不上（和别的东西连成一块了）就当这一帧没看到我。"""
        lo_h = 0.8 * (getattr(self, "crouch_h", None) or self.me_h * 0.6)
        near = [b for b in bs if b[0] < self.me_x + self.me_w and b[0] + b[2] > self.me_x and b[1] < self.ground + 4
                and 0.65 * self.me_w <= b[2] <= 1.6 * self.me_w and lo_h <= b[3] <= 1.3 * self.me_h]
        return min(near, key=lambda b: abs(b[0] - self.me_x)) if near else None

    # ---------------- 障碍和速度 ----------------
    def obstacles(self, bs, me, prev_bs):
        """会撞上的东西：在我前面、在我够得着的高度里、高出地面、而且真的在朝我过来
        （上一帧它在右边一点、高度不变）。不动的分数、月亮、星星，地面线下的小石子都不算。"""
        reach = self.ground - self.top - self.me_h - 10          # 跳得再高也够不着的地方不算
        floor = getattr(self, "floor", None)
        W = self.box[2] - self.box[0]
        out, self.background_cands = [], []
        for b in bs:
            if me is not None and b == me:
                continue
            x, y, w, h = b
            if x + w < self.me_x or (x < self.me_x + self.me_w * 0.5 and abs(x - self.me_x) < 8):
                continue                                          # 已经过去了的、就是我
            lo_h = 0.8 * (getattr(self, "crouch_h", None) or self.me_h * 0.6)
            if x < self.me_x + self.me_w and x + w > self.me_x and 0.65 * self.me_w <= w <= 1.6 * self.me_w \
                    and lo_h <= h <= 1.3 * self.me_h:
                continue                                          # 在我这一列、大小又像我：是我（我没认出来的那一帧）
            if floor is not None and y >= floor - 2:
                continue                                          # 整个在地面线下面：地面的花纹
            if y + h < reach or y > self.ground + 4:
                self.background_cands.append(b)                   # 高到够不着：背景（记进表，默认没用的）
                continue
            if h < 0.12 * self.me_h:
                continue                                          # 太矮，挡不住我
            step = (self.speed or 0) * getattr(self, "dt", 1 / 60)   # 照地面的速度，这一帧该挪多少
            lo, hi = (0.5 * step, 2.2 * step + 2) if step > 1 else (1, 100)   # 飞的可以比地面快一些
            coming = any(abs(p[1] - y) < 8 and abs(p[3] - h) < 10 and abs(p[2] - w) < 10 and lo <= p[0] - x <= hi
                         for p in prev_bs or [])
            static = any(abs(p[0] - x) < 3 and abs(p[1] - y) < 3 and abs(p[2] - w) < 4 for p in prev_bs or [])
            entering = x + w >= W - 25 and not static             # 刚从右边进来：还没有上一帧可比（贴着右边不动的是分数）
            if coming or entering or self.mem.user_says_danger(b):   # 你在表里把这种背景改成危险的，也照躲
                out.append(b)
            else:
                self.background_cands.append(b)                   # 不朝我过来（不动的、比地面慢的远景）：背景
        return out

    def threats(self, f, cands):
        """候选里哪些要躲、躲的先后：照记忆表（画面上的东西）里这一家的类别和伤害程度；表里没有，就按形状先猜。
        伤害程度低、又没确认过（只是猜的）的，这一局可以试一回：不躲，碰碰看（试了没事就会被纠正成「没用的」）。"""
        out, self.cost = [], {}
        self.mem.frame_sigs = {}
        W = self.box[2] - self.box[0]
        for b in cands:
            whole = b[0] + b[2] < W - 25 and self.clean(f, b)     # 整个进了画面、截得干净，才认得准样子
            sig, prior = self.mem.sig_of(f, b, whole), self.prior(b)
            if whole:
                self.mem.seen(sig, f, b, prior)
            if sig in self.mem.mine:
                continue
            role, harm, sure = self.mem.judge(sig, prior, whole)
            if role not in ("bad", "wall", "enemy"):
                continue
            cost = HARM_COST.get(harm, 100)
            known = whole and sig in self.mem.roles                  # 认清了是哪一家的才试（半截的、刚冒出来的不试）
            if known and not sure and harm in ("掉血", "挡路") and self.mem.may_try(sig):
                cost = 0                                          # 试一回：不躲
            out.append(b)
            self.cost[b] = cost
        return out

    def clean(self, f, b):
        """这一帧这个东西截得干不干净：背景色和上一帧一样（不在日夜渐变里）、它在框里占的比例正常（不是一大片背景）、
        没和我连在一起。不干净就不存图、不拿来新开一家（只照认识的去躲）。"""
        x, y, w, h = b
        if getattr(self, "bg_prev", None) is not None and np.abs(self.bg_prev - self.bg).sum() > 30:
            return False
        if x < self.me_x + self.me_w + 4:
            return False
        H, W = f.shape[:2]
        if x <= 2 or y <= 2 or x + w >= W - 2 or y + h >= H - 2:
            return False                                  # 被画面边缘切掉了一截
        crop = f[y:y + h, x:x + w].astype(np.int16)
        fg = (np.abs(crop - self.bg).sum(2) > FG) if crop.size else np.zeros((1, 1), bool)
        share = fg.mean()
        if not 0.12 <= share <= 0.9:
            return False
        k, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(fg.astype(np.uint8), np.ones((3, 3), np.uint8)))
        areas = sorted(st[1:, cv2.CC_STAT_AREA], reverse=True)
        return not (len(areas) > 1 and areas[1] > 0.25 * areas[0])   # 两块差不多大的粘在一起（鸟带着一朵云）：不完整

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
        while True:
            f, t = self.frame()
            if f is None:
                continue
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
                lines = [f"{getattr(self.win, 'program', self.win.app)}  横版  第 {rnd} 局  活了 {alive:.1f} 秒",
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

    def groups(self, obs):
        """前面要躲的，按从近到远；挨得太近、落地以后来不及再跳的，合成一组（当成一棵很宽的）。"""
        cost = getattr(self, "cost", {})
        ahead = sorted((o for o in obs if cost.get(o, 100) > 0 and o[0] + o[2] > self.me_x), key=lambda b: b[0])
        out = []
        regap = self.speed * (self.latency + 0.08) + self.me_w      # 落地到能再跳起来，地面滚过去这么远
        for o in ahead:
            x, y, w, h = o
            if out and x - (out[-1][0] + out[-1][2]) < regap:
                gx, gy, gw, gh = out[-1]
                top = min(gy, y)
                out[-1] = (gx, top, x + w - gx, max(gy + gh, y + h) - top)
            else:
                out.append(o)
        return out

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
        return KNOW / f"{getattr(self.win, 'program', self.win.app)}.runner.json"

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

    def run(self, rounds=3):
        if not self.wait_visible():                    # 一开始就要露出来：被挡住时浏览器会暂停它，框区域、认我都会失败
            self.say("跑酷：游戏窗口一直被挡着，没法开始")
            return []
        self.wait_moving()
        if not self.start_stream():
            self.say("跑酷：画面上没找到在动的地方，没法开始")
            return []
        for k in range(3):                         # 框区域时可能已经撞了：这时按跳键是重开不是跳，多试几次
            if self.find_me():
                break
            self.say("  按跳键没看到谁往上动（多半刚撞了、按的是重开），等一下再试")
            time.sleep(1.0)
        else:
            self.say("跑酷：按跳键没看到谁往上动，认不出我")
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
            alive, jumps, how, last = self.play_round()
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
from .paths import STATE_DB as USER_DB


class ThingMemory:
    """画面上的东西（记忆窗口那张表）：每种东西按样子分家、带截图记进去；你改的说了算（每秒重读）；
    经验也自己记：从我身上穿过去我没死 = 碰了没事，撞上死了 = 危险。RP_NOMEM=1 时不读不写。"""
    CONTACT_OK = 0.3          # 碰上以后又活了这么久：碰了没事

    def __init__(self, ctl):
        import os
        self.ctl, self.on = ctl, not os.environ.get("RP_NOMEM")
        self.program = getattr(ctl.win, "program", ctl.win.app)
        self.roles, self.told, self.synced = {}, {}, 0.0
        self.written, self.pics = set(), {}         # pics：这一回见到的每种样子的截图（并家时要带上）
        self.pending, self.harmless, self.deaths = {}, {}, {}
        self.last_cands = []
        self.mine = set()                 # 模型认出是「我」的那几种样子
        self.session_sigs, self.frame_sigs = set(), {}

    def book(self):
        if not hasattr(self, "_book"):
            from cyber_worker.engine.things import ThingBook
            from cyber_worker.infra.sqlite.db import connect
            from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
            self._book = ThingBook(SqliteRecordStore(connect(USER_DB), "thing"))
        return self._book

    def look(self, f, b):
        """一个东西长什么样：在地上还是空中、多高多宽（相对我）、色系和对比强弱（相对背景）、8×8 剪影。
        颜色只看色系和对比强弱，不看比背景亮还是暗：夜里整体反色时这个会翻过来，色系和对比强弱不会。"""
        c = self.ctl
        x, y, w, h = b
        grounded = y + h >= c.ground - 0.15 * c.me_h
        hq = max(1, int(round(4 * h / c.me_h)))
        wq = "窄" if w < 0.6 * c.me_h else "中" if w < 1.3 * c.me_h else "宽"
        crop = f[y:y + h, x:x + w].astype(np.int16)
        bg = c.bg if c.bg is not None else crop.reshape(-1, 3)[0]
        fg = np.abs(crop - bg).sum(2) > FG
        if fg.sum() < 4:
            return None
        sil = cv2.resize(fg.astype(np.float32), (8, 8), interpolation=cv2.INTER_AREA) > 0.35
        col = crop[fg].mean(0)
        r, g, bl = col
        mx, mn = max(r, g, bl), min(r, g, bl)
        if mx - mn < 40:
            hue = "灰"
        else:
            hue = "红" if mx == r and g < 0.7 * r else "黄" if mx == r or (mx == g and r > 0.7 * g) else \
                  "绿" if mx == g else "蓝" if bl > 1.2 * r else "紫"
        contrast = "强" if np.abs(col - bg).sum() > 250 else "弱"
        return {"where": "地上" if grounded else "空中", "hq": hq, "wq": wq, "hue": hue, "contrast": contrast,
                "sil": "".join("1" if v else "0" for v in sil.ravel())}

    @staticmethod
    def _parse(sig):
        p = sig.split(":")
        if len(p) != 7 or p[0] != "runner2":
            return None
        return {"where": p[1], "hq": int(p[2][1:]), "wq": p[3], "hue": p[4], "contrast": p[5], "sil": bin(int(p[6], 16))[2:].zfill(64)}

    @staticmethod
    def _same(a, b):
        """是不是同一种：在地上 / 空中一样、色系一样、高矮差不超过一档、剪影差不超过 12 格（每帧位置有细小差别）。"""
        if a["where"] != b["where"] or a["hue"] != b["hue"] or abs(a["hq"] - b["hq"]) > 1:
            return False
        return sum(x != y for x, y in zip(a["sil"], b["sil"])) <= 12

    def sig_of(self, f, b, whole=True):
        """这个东西属于哪一家：和认识的各家比（形状 + 颜色 + 大小），像就是那一家，都不像就是新的一家。"""
        lk = self.look(f, b)
        if lk is None:
            sg = self.coarse(b)
        else:
            best, sg = 99, None
            for k in list(self.roles) + list(self.session_sigs):
                o = self._parse(k)
                if o and self._same(lk, o):
                    d = sum(x != y for x, y in zip(lk["sil"], o["sil"])) + 4 * abs(lk["hq"] - o["hq"])
                    if d < best:
                        best, sg = d, k
            if sg is None:
                sg = f"runner2:{lk['where']}:高{lk['hq']}:{lk['wq']}:{lk['hue']}:{lk['contrast']}:{int(lk['sil'], 2):016x}"
                if whole:                     # 只露出一半的剪影不准：不拿它新开一家，只用来查认识的
                    self.session_sigs.add(sg)
        self.frame_sigs[b] = sg
        return sg

    def coarse(self, b):
        c = self.ctl
        x, y, w, h = b
        grounded = y + h >= c.ground - 0.15 * c.me_h
        return f"runner:{'地上' if grounded else '空中'}:高{max(1, int(round(4 * h / c.me_h)))}"

    def sig(self, b):
        """这一帧已经认过的就用认过的。"""
        return self.frame_sigs.get(b) or self.coarse(b)

    def name(self, sig):
        p = sig.split(":")
        if len(p) >= 6:
            return f"{p[1]}的{p[4]}色东西（高约我的{p[2][1:]}/4，{p[3]}）"
        return f"{p[1]}的东西（高约我的{p[2][1:] if len(p) > 2 else '?'}/4）"

    def judge(self, sig, prior, whole=True):
        """→ (角色, 伤害程度, 确认过没有)。跑酷类撞上就输：挡路的、危险的，没单独记过伤害的都按一碰就死。
        没进全画面的（样子不准）：按同一高度、同在地上 / 空中的那几家里最危险的来。"""
        from cyber_worker.engine.things import ROLE
        r = self.roles.get(sig)
        if r is None and not whole:
            pre = ":".join(sig.split(":")[1:3])                  # 在地上 / 空中 + 高矮一样的那几家
            same = [x for k, x in self.roles.items() if ":".join(k.split(":")[1:3]) == pre]
            if same:
                r = max(same, key=lambda x: HARM_COST.get(self.harm(x), 100) if x["role"] != "none" else -1)
        if r is None:
            role = ROLE.get(prior, "bad")
            return role, ("没事" if role == "none" else "一碰就死"), False
        return r["role"], self.harm(r), r["by"] in ("seen", "user") or r.get("harm_by") in ("seen", "user")

    def harm(self, r):
        if r["role"] in ("bad", "wall", "enemy") and not r.get("harm_by"):
            return "一碰就死"
        return r["harm"]

    def may_try(self, sig):
        """伤害程度低的、没确认过的：每一局每一家最多试一回。"""
        tried = self.__dict__.setdefault("tried", set())
        if sig in tried:
            return sig in getattr(self, "trying_now", set())      # 这一局已经决定试它：同一个东西接着不躲
        tried.add(sig)
        self.__dict__.setdefault("trying_now", set()).add(sig)
        self.ctl.say(f"  试一下：{(self.roles.get(sig) or {}).get('name') or self.name(sig)} 只是猜的、伤害不大，这次不躲，碰碰看")
        return True

    def role(self, sig, prior):
        return self.judge(sig, prior)[0]

    def sync(self, force=False):
        if not self.on:
            return
        if not force:
            self.take_answers()
        if not force and time.time() - self.synced < 1.0:
            return
        self.synced = time.time()
        self.roles = self.book().roles(self.program)
        for sg, r in self.roles.items():
            was = self.told.get(sg)
            if was is not None and was != (r["kind"], r["by"]) and r["by"] == "user":
                self.ctl.say(f"你在记忆里改了：{r['name'] or '这种东西'} → {r['kind']}，马上按新的来")
            self.told[sg] = (r["kind"], r["by"])

    def seen(self, sig, f, b, prior):
        if not self.on or sig in self.written:
            return
        self.written.add(sig)
        if sig not in self.roles:                     # 第一次见：截图，按形状先猜的记进去（标「猜的」），再请模型看
            self.pics[sig] = self.pic(f, b)
            self.book().learn(self.program, sig, by="model", kind=prior, name=self.name(sig), pic=self.pics[sig])
            self.sync(force=True)
            self.ask_llm(sig, f, b)

    def ask_llm(self, sig, f, b):
        """请模型看这种东西：是什么、哪一类、碰了会怎样、有几成把握。后台问（要好几秒），回来了在主线程写进表。"""
        import threading

        from . import llm_label
        self.__dict__.setdefault("answers", [])
        c = self.ctl
        x, y, w, h = b
        me = (c.me_x, c.ground - c.me_h, c.me_x + c.me_w, c.ground)
        desc = self.name(sig).replace("东西", "东西，") + "，从右边朝我过来"
        i = c.a.info or {}
        names = sorted({r.get("name") for r in self.roles.values() if r.get("name") and "东西（" not in r.get("name")})
        ctx = (f"这是跑酷躲避类的游戏（目标：{i.get('goal')}）：我自己一直往前跑，只能跳和蹲，撞上障碍就输了。"
               "地面上起伏的小包、画面上的分数、云和星星这些不会撞死我的，标成空地。\n"
               + (f"这个游戏里已经认识的东西有：{'、'.join(names)}。要是和其中某一种是同一样东西（只是大小、姿势不同），"
                  "what 就用一模一样的名字。\n" if names else ""))

        def work():
            try:
                res, sec = llm_label.ask(f, [(1, (x, y, x + w, y + h), desc)], me, context=ctx, want_harm=True)
            except Exception as e:
                self.answers.append((sig, None, str(e)))
                return
            self.answers.append((sig, res.get(1), sec))
        threading.Thread(target=work, daemon=True).start()

    def note_background(self, f, bgs):
        """程序按「不朝我过来 / 够不着」筛掉的背景（月亮、星星、云）也记进表：按样子分家、带完整的截图、名字写「背景」，
        默认没用的，不问模型（省时间）。半秒整理一次。你改了它，或者真撞上了，就按你的、按经验来。"""
        if not self.on or time.time() - getattr(self, "_bg_t", 0) < 0.5:
            return
        self._bg_t = time.time()
        for b in bgs[:6]:
            if not self.ctl.clean(f, b) or b[0] + b[2] >= f.shape[1] - 25:
                continue
            sig = self.sig_of(f, b, True)
            if sig in self.roles or sig in self.written:
                continue
            self.written.add(sig)
            self.book().learn(self.program, sig, by="model", kind="没用的", harm="没事",
                              name="背景：" + self.name(sig).replace("的", "", 1), pic=self.pic(f, b))
            self.sync(force=True)

    def user_says_danger(self, b):
        """这种样子你（或者亲身经验）定成了要躲的：不管它动不动都躲。"""
        if not self.roles:
            return False
        f = getattr(self.ctl, "_frame", None)
        if f is None:
            return False
        lk = self.look(f, b)
        if lk is None:
            return False
        for k, r in self.roles.items():
            if r["by"] in ("user", "seen") and r["role"] in ("bad", "wall", "enemy"):
                o = self._parse(k)                        # 比「同一家」严：高矮、宽窄都一样，剪影差不超过 6 格（小星星别当成鸟）
                if o and o["where"] == lk["where"] and o["hq"] == lk["hq"] and o["wq"] == lk["wq"] and o["hue"] == lk["hue"] \
                        and sum(x != y for x, y in zip(lk["sil"], o["sil"])) <= 6:
                    return True
        return False

    def same_name(self, sig, what, kind):
        """表里同名、同角色的另一项（的任意一种样子）；没有返回 None。"""
        from cyber_worker.engine.things import ROLE, kind_of
        if not what:
            return None
        avoid = lambda r: r in ("bad", "wall", "enemy")      # 只看「要不要躲」：模型说「障碍」、表里存成「危险」也算同一类
        want = avoid(ROLE.get(kind_of(kind) or "", "bad"))
        where = sig.split(":")[1] if ":" in sig else ""
        for k, r in self.roles.items():                     # 还要在地上 / 空中一样：名字被套错（把鸟叫成仙人掌）也不会并错
            if k != sig and r.get("name") == what and avoid(r["role"]) == want and k.split(":")[1:2] == [where]:
                return k
        return None

    def merge_same_names(self):
        """表里同名、同样「要不要躲」的几项合成一项（你定的、亲身碰过的那一项为主），改一次全跟着改。"""
        from cyber_worker.engine.things import RANK
        avoid = lambda k: k in ("危险", "障碍", "敌人")
        book, groups = self.book(), {}
        for x in book.items(self.program):
            where = x["looks"][0]["sig"].split(":")[1] if x.get("looks") else ""
            groups.setdefault((x.get("name"), avoid(x["kind"]), where), []).append(x)
        n = 0
        for (name, _, _), xs in groups.items():
            if not name or len(xs) < 2:
                continue
            xs.sort(key=lambda x: (-RANK.get(x.get("by"), 0), -len(x.get("looks", []))))
            main = xs[0]["looks"][0]["sig"]
            for x in xs[1:]:
                book.delete(self.program, x["id"])
                for lk in x.get("looks", []):
                    book.learn(self.program, lk["sig"], by="model", family=main, pic=lk.get("pic", ""), name=name)
                n += 1
        if n:
            self.ctl.say(f"  记忆表里同名的 {n} 项并进了各自的那一项")
            self.roles = book.roles(self.program)        # 合并造成的变化不是你改的：直接记下，不提示
            self.told = {k: (r["kind"], r["by"]) for k, r in self.roles.items()}

    def take_answers(self):
        """模型的判断回来了：写进表（标「猜的」，亲身碰过的、你定的不会被它改）。"""
        while getattr(self, "answers", None):
            sig, ans, sec = self.answers.pop(0)
            if ans is None:
                self.ctl.say(f"  问模型没成：{sec}")
                continue
            role, sure, what, kind, harm = ans
            if kind == "我的一部分":                  # 认出来是我自己（跳在半空时）：不是外面的东西，不记，以后也不当候选
                self.mine.add(sig)
                self.ctl.say(f"  模型看了：{self.name(sig)} 是我自己（{what}），不记")
                continue
            family = self.same_name(sig, what, kind)
            if family:                            # 表里已经有同名同类的（「仙人掌」）：这种样子并进那一项，改一次全跟着改
                cur = self.book().find(self.program, sig)
                if cur and cur.get("by") == "model" and len(cur.get("looks", [])) == 1:
                    self.book().delete(self.program, cur["id"])
                self.book().learn(self.program, sig, by="model", kind=kind, name=what, harm=harm,
                                  family=family, pic=self.pics.get(sig, ""))
                self.ctl.say(f"  「{what}」又一种样子，并进表里已有的那一项")
            else:
                self.book().learn(self.program, sig, by="model", kind=kind, name=what or self.name(sig), harm=harm)
            self.ctl.say(f"  模型看了（{sec:.0f} 秒）：{self.name(sig)} 是「{what}」，{kind}，碰了{harm or '?'}（把握 {sure:.0%}）")
            self.sync(force=True)

    def pic(self, f, b):
        import base64
        x, y, w, h = b
        crop = f[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2]
        if crop.size == 0:
            return ""
        k = 36 / max(crop.shape[:2])
        crop = cv2.resize(crop, (max(1, int(crop.shape[1] * k)), max(1, int(crop.shape[0] * k))), interpolation=cv2.INTER_NEAREST)
        ok, png = cv2.imencode(".png", cv2.cvtColor(crop, cv2.COLOR_RGB2BGR))
        return "data:image/png;base64," + base64.b64encode(png.tobytes()).decode() if ok else ""

    def contact(self, cands, me, airborne):
        """这一帧哪些东西和我挨上了（横着叠上、竖着也叠上）；挨上以后又活了一会儿 = 碰了没事。"""
        self.last_cands = cands
        now = time.time()
        if me is not None and me[2] > 1.3 * self.ctl.me_w:
            me = None                     # 我和别的东西连成一块了：看不清谁碰了谁，这一帧不算
        if me is not None:
            mx0, mx1, my0, my1 = me[0], me[0] + self.ctl.me_w, me[1], me[1] + me[3]
            for b in cands:
                x, y, w, h = b
                ox = min(x + w, mx1) - max(x, mx0)
                feet_in = my1 - y                                   # 我的脚踩进它身体里多深
                if ox >= 0.5 * min(w, self.ctl.me_w) and feet_in >= 0.4 * h:   # 真的穿过它（跳过去擦个边不算）
                    self.pending.setdefault(self.sig(b), (now, x + w))   # sig(b)：这一帧 threats 已经认过的
        # 碰上的那个完全从我身后过去了、我还活着，才算碰了没事（输了以后结算画面还在动一会儿，只按时间算会记错）
        for sg, (t, right) in list(self.pending.items()):
            gone = not any(self.sig(b) == sg and b[0] + b[2] >= self.ctl.me_x for b in cands)
            if gone and now - t > self.CONTACT_OK:
                self.harmless[sg] = self.harmless.get(sg, 0) + 1
                del self.pending[sg]

    def died(self):
        """输了：最后挨着我的那种（没有就是离我最近的那个）记一笔危险。"""
        c = self.ctl
        if self.pending:
            sg = max(self.pending, key=lambda k: self.pending[k][0])
        else:                                     # 撞上那一下我和它常常连成一块：看最后几帧里离我最近、竖着和我叠得最多的
            best, sg = -1e9, None
            for f, me, obs, *_ in getattr(c, "trace", [])[-12:]:   # 往前多看几帧：撞上那一下早就连成一块了
                if me is None:
                    continue
                for b in obs:
                    gap = b[0] - (c.me_x + c.me_w)
                    oy = min(b[1] + b[3], me[1] + me[3]) - max(b[1], me[1])
                    score = oy - max(0, gap)                         # 竖着叠得多、离得近的
                    if oy > 0 and gap < 120 and score > best:
                        best, sg = score, self.sig_of(f, b)
            if sg is None:
                return
        self.deaths[sg] = self.deaths.get(sg, 0) + 1
        self.pending.clear()

    def keep_name(self, sg):
        """表里已经有名字（模型起的「仙人掌」、你起的）就不改；没有才用样子的描述。"""
        return "" if (self.roles.get(sg) or {}).get("name") else self.name(sg)

    def flush(self):
        """一局结束写进表：亲身碰过的（seen）。你定过的不会被改，只记一笔对不上。"""
        if not self.on:
            self.harmless, self.deaths = {}, {}
            return
        for sg, n in self.harmless.items():
            had = self.book().find(self.program, sg) or {}
            if had.get("deaths", 0) > 0 and had.get("kind") != "没用的":
                continue                  # 撞死过就是铁证：之后「碰了没事」多半是看错了，不翻过来
            if sg in getattr(self, "tried", set()):
                self.ctl.say(f"  试过了：{self.name(sg)} 碰了没事，原来认错了，改成「没用的」")
            self.book().learn(self.program, sg, by="seen", kind="没用的", name=self.keep_name(sg), touched=n, harm="没事")
        for sg, n in self.deaths.items():
            self.book().learn(self.program, sg, by="seen", kind="危险", name=self.keep_name(sg), touched=n, deaths=n, harm="一碰就死")
        self.tried, self.trying_now = set(), set()
        if self.harmless or self.deaths:
            self.ctl.say("  记进「画面上的东西」：" + "；".join(
                [f"{self.name(sg)} 碰了没事 {n} 回" for sg, n in self.harmless.items()] +
                [f"{self.name(sg)} 撞死 {n} 回" for sg, n in self.deaths.items()]))
        self.harmless, self.deaths = {}, {}
        self.sync(force=True)
