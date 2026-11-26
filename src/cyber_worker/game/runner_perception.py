"""看画面：找会动的区域、找自己、障碍和威胁、背景"""

import time

import cv2
import numpy as np

from . import env
from .thing_memory import FG, HARM_COST

STILL_PX = 30        # 两帧之间变了的像素少于这个算「没动」


class PerceptionMixin:
    """RunnerController 的一部分（mixin）：看画面：找会动的区域、找自己、障碍和威胁、背景"""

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
