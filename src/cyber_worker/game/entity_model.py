"""以物体为单位的世界模型（object-centric world model）：只看画面，靠经历学出每种东西是什么、怎么动、碰了会怎样。
颜色、形状、背景、格子大小每个游戏都可能不同，不靠预先给的标签。

通用规则（不针对哪个游戏）：
  1. 按方向键跟着动的那个 = 我；它一步挪多远 = 一格多大。
  2. 会动的东西：默认危险。一直同一个方向、同一个速度在飞的 = 按直线推它的路线；别的 = 当追兵（随机地朝我来）。
  3. 开局就在、不动的东西：先当不能碰。闲着的时候挑最少的那种去试一下：
     加分了 → 好东西（以后去吃）；死了 → 危险（以后绕开）；走进去什么都没发生 → 空地。
  4. 开局没有、半路突然冒出来、又不动的一片 = 要炸的区域，赶紧离开。
  5. 同一个游戏里学到的会记住（踩过一次坑，下一局就知道）。
游戏真正给的只有：画面、分数、死没死。

  python entity_model.py [游戏 ...]          # 只看画面 vs 知道标签，比死亡率和得分
  python entity_model.py --watch [游戏 ...]  # 开窗口看它只看画面怎么玩（画面是随机皮肤）
"""
import colorsys
import random
import sys
import time

import cv2
import numpy as np

from . import appearance_prior, grid_sim, lookahead, motion_model
from .grid_sim import DELTA, Enemy, World

SPOT: dict = {}  # 最近一次高光发生在哪：{"t": 时刻, "at": (x, y) 整个窗口里的 0–1}；play 报给工作室

SHAPES = ["square", "circle", "diamond", "cross", "ring", "triangle"]
KINDS = ["wall", "me", "coin", "chase", "patrol", "fall", "lane", "turret", "bullet", "warn", "hot", "pit", "spike", "wave", "arc", "homing", "emitter"]


# ---------- 画面：随机皮肤 ----------

# 业界惯例（大致）：奖励 = 小、亮、暖色金黄 / 宝石色、圆；墙 = 大块、灰暗、方；危险 = 红橙紫、尖；子弹 = 小、亮、红橙
CONV = {
    "coin": ((40, 62), (0.6, 1.0), (0.8, 1.0), ["circle", "diamond", "ring"], 0.55),
    "wall": ((0, 360), (0.0, 0.2), (0.35, 0.6), ["square"], 1.0),
    "pit": ((0, 360), (0.0, 0.3), (0.03, 0.1), ["square"], 1.0),
    "spike": ((0, 360), (0.0, 0.15), (0.75, 0.9), ["triangle"], 0.8),
    "warn": ((0, 25), (0.3, 0.45), (0.5, 0.7), ["square"], 1.0),
    "hot": ((5, 30), (0.9, 1.0), (0.9, 1.0), ["square"], 1.0),
    "me": ((180, 230), (0.4, 0.9), (0.85, 1.0), ["circle", "square", "diamond"], 0.85),
}
HAZARD = ((-40, 25), (0.65, 1.0), (0.6, 1.0), ["triangle", "cross", "diamond"], 0.8)
SHOT = ((-30, 50), (0.6, 1.0), (0.85, 1.0), ["circle", "diamond"], 0.4)


class Skin:
    def __init__(self, rng, style="random"):
        self.size = {}
        if style == "convention":
            return self._convention(rng)
        self.cell = rng.randint(18, 34)
        dark = rng.random() < 0.6
        self.bg = tuple(int(v) for v in ((rng.randint(10, 45),) * 3 if dark else (rng.randint(215, 245),) * 3))
        hues = rng.sample(range(0, 360, 360 // 26), len(KINDS))
        self.look = {}
        for k, h in zip(KINDS, hues):
            r, g, b = colorsys.hsv_to_rgb(h / 360, rng.uniform(0.55, 1.0), rng.uniform(0.6, 1.0) if dark else rng.uniform(0.35, 0.8))
            self.look[k] = ((int(r * 255), int(g * 255), int(b * 255)), rng.choice(SHAPES))

    def _convention(self, rng):
        """按业界惯例配色配形状，带随机变化；两成的游戏故意反着来（比如红色尖角的是奖励）。"""
        self.cell = rng.randint(18, 34)
        dark = rng.random() < 0.7
        self.bg = tuple(int(v) for v in ((rng.randint(10, 40),) * 3 if dark else (rng.randint(200, 235),) * 3))
        self.look, used = {}, set()
        self.anti = rng.random() < 0.2
        for k in KINDS:
            spec = CONV.get(k) or (SHOT if k in ("bullet", "wave", "arc") else HAZARD)
            for _ in range(50):
                h = rng.uniform(*spec[0]) % 360
                r, g, b = colorsys.hsv_to_rgb(h / 360, rng.uniform(*spec[1]), rng.uniform(*spec[2]))
                col = (int(r * 255), int(g * 255), int(b * 255))
                if col not in used and sum(abs(a - b) for a, b in zip(col, self.bg)) > 60:
                    break
            used.add(col)
            self.look[k] = (col, rng.choice(spec[3]))
            self.size[k] = spec[4]
        if self.anti:                     # 反惯例：奖励长得像危险，某种危险长得像奖励
            bad = rng.choice(["chase", "patrol", "fall", "lane", "bullet"])
            self.look["coin"], self.look[bad] = self.look[bad], self.look["coin"]
            self.size["coin"], self.size[bad] = self.size[bad], self.size["coin"]

    def shape(self, img, x, y, kind):
        col, sh = self.look[kind]
        c = self.cell
        p = max(1, int(c * (1 - self.size.get(kind, 0.8)) / 2)) if kind in self.size else max(2, c // 8)
        x0, y0, x1, y1 = x * c + p, y * c + p, (x + 1) * c - p - 1, (y + 1) * c - p - 1
        cx, cy, r = (x0 + x1) // 2, (y0 + y1) // 2, (x1 - x0) // 2
        if sh == "square":
            cv2.rectangle(img, (x0, y0), (x1, y1), col, -1)
        elif sh == "circle":
            cv2.circle(img, (cx, cy), r, col, -1)
        elif sh == "ring":
            cv2.circle(img, (cx, cy), r, col, max(2, c // 7))
        elif sh == "diamond":
            cv2.fillPoly(img, [np.array([(cx, y0), (x1, cy), (cx, y1), (x0, cy)])], col)
        elif sh == "triangle":
            cv2.fillPoly(img, [np.array([(cx, y0), (x1, y1), (x0, y1)])], col)
        else:
            t = max(2, c // 6)
            cv2.rectangle(img, (cx - t, y0), (cx + t, y1), col, -1)
            cv2.rectangle(img, (x0, cy - t), (x1, cy + t), col, -1)

    def render(self, w: World):
        img = np.zeros((w.h * self.cell, w.w * self.cell, 3), np.uint8)
        img[:] = self.bg
        for c in w.walls:
            self.shape(img, *c, "wall")
        for c in w.pits:
            self.shape(img, *c, "pit")
        for c in w.spikes:
            if grid_sim.spike_up(w, c):
                self.shape(img, *c, "spike")
        for e in w.enemies:
            if e.kind in ("beam", "bomb"):
                for c in e.cells:
                    self.shape(img, *c, "warn" if e.timer > 0 else "hot")
        for g in w.goals:
            self.shape(img, *g, "coin")
        for e in w.enemies:
            if e.kind in self.look and 0 <= e.x < w.w and 0 <= e.y < w.h:
                self.shape(img, e.x, e.y, e.kind)
        self.shape(img, *w.head, "me")
        return img


# ---------- 看懂画面：只用通用规则 ----------

MAX_JOBS = 1      # 一次只问一个问题；问的时候新发现的先攒着，答完再一起发（本地服务器只有一个，同时问反而互相拖慢）
CYCLE_MIN_FLIPS = 5   # 同一格变过这么多次才算轮换（时变危险）
CYCLE_KEEP = 24       # 每格留最近几次变化
CYCLE_STALE = 4.0     # 秒：这么久没变过就不当轮换了
CYCLE_MARGIN = 1      # 推演时危险段前后各多算一步
UNTESTED = 0.5       # 没亲身确认过的好东西，价值打几折
EFFECT_WIN = 40       # 延迟效果看碰完以后多少帧
STREAK_GAP = 12      # 两次得分隔不超过这么多步才算连上（连杀式：断了就重新数）
STREAK_TIERS = (3, 5, 8, 12, 20)  # 连到这几档才说一句、标一个点（三连、五连……）
BIG_GAIN_X, BIG_GAIN_MIN, BIG_GAIN_AFTER = 3, 3, 5  # 一次得分 ≥ 这一局平常的 3 倍且 ≥ 3 分（先攒 5 次再比）：大爆发
EFFECT_BASE = 80      # 平常的得分速度按之前多少帧算
EFFECT_MIN = 0.8      # 多得这么多分才算有好处
RETRY_AFTER = 60     # 模型答「看不出来」后，过几帧再问
SECOND_SHARE = 0.2   # 第二种颜色占到这么多，才算这个东西外观的一部分（高光、眼睛这种小点不算）


def appearance(fg):
    """一格的外观（颜色直方图，取最多的一两种颜色）：一种主色就是那个颜色本身（和以前一样），
    两种颜色占得都不少就是 (主色, 第二色)——地刺升起 / 落下、礼盒这种多色的东西因此分得开。"""
    vals, n = np.unique(fg, axis=0, return_counts=True)
    order = np.argsort(-n)
    first = tuple(int(v) for v in vals[order[0]])
    if len(order) > 1 and n[order[1]] >= SECOND_SHARE * len(fg):
        return (first, tuple(int(v) for v in vals[order[1]]))
    return first


def _rgb(v):
    v = int(v)
    return (v >> 16 & 255, v >> 8 & 255, v & 255)


def primary(s):
    """外观里的主色（单色外观就是它本身）。"""
    return s[0] if s and isinstance(s[0], tuple) else s
SEEN_ASK = 2      # 新东西连着看到几帧就去问（防一闪而过的杂色）
COLOR_WORDS = ("白色", "灰色", "黑色", "黄色", "红色", "橙色", "绿色", "蓝色", "紫色")


class EntityModel:
    """编码器 + 物体模型：画面 → 每格的物体；每种物体的角色（奖励 / 危险 / 障碍 / 空地，得分头和结束头）、
    运动模型（追我、走固定路线……按预测准不准挑）、寿命和时变危险，都从经历里统计；模型的标注只当先验。"""

    def __init__(self):
        self.cell = None
        self.me = None
        self.mine = set()            # 程序亲手确认是「我的一部分」的（身子、尾巴）：不当外面的东西，不问模型
        self.fixed = {}              # 确认过的角色（人工标注 / 亲身观测）：good / wall / bad / none，压过下面的推测规则
        self.bg = None
        self.cls = {}             # 外观 -> {"role": unknown/good/bad/neutral, "moves": 次数, "native": 开局就有}
        self.trying = None        # 正在试的那种东西
        self.ask = None           # 问模型：ask(外观) -> {"good","bad","none"} 概率；None = 没有模型
        self.delay = 70           # 模型想几帧才回（一帧约 0.15 秒：70 帧 ≈ 10 秒）
        self.wait_label = False   # 等标记回来之前不去试
        self.labels, self.pending, self.clock, self.batch_due = {}, {}, 0, 0
        self.real_llm, self.future, self.asked, self.prev_head = False, None, set(), None
        self.jobs = []              # 在后台问模型的问题（异步，可以同时有几个）：(future, 编号 → 外观)
        self.verbs = {}             # 每种东西碰到时怎么说（模型给的，和它搭配）：字幕用
        self.on_ask = None          # 有没有在后台问模型变了就告诉它（True / False）：页面显示「思考中」
        self.echo = None            # 模型的回答一到就打出来（agent.py 接上 say）
        self.retry = {}             # 模型答「看不出来」的：到第几帧再问
        self.effects, self.score_hist = [], []   # 延迟效果：碰过还没算完的 [(外观, 第几帧, 当时得分, 平常速度)]、得分记录
        self.born, self.life = {}, {}            # 每个东西冒出来是第几帧；每种东西自己消失前能存在几帧（观察到的）
        self.gone = {}                           # 每种东西：被我吃掉几次、自己消失几次
        self.cell_sig, self.flips = {}, {}   # 每格现在的样子、样子变过的记录 [(时间, 旧, 新)]——认时变危险（time-varying hazard）用
        self.tick_s = 0.15          # 一步多少秒（agent.py 按实际走一格的时间更新）
        self.last_gain, self.last_reask = 0, 0
        self.hp_now = self.last_hp = 0
        self.pend_block = None
        self.hist, self.pred, self.motion = {}, {}, motion_model.Scorer()
        self.use_looks = True     # 没经历、没标记时，按业界惯例从外观先猜
        self.log = []
        self.notes = []
        self.kinds, self.whats = {}, {}
        self.touched = []         # 最近踩过的不动的东西（分数晚到时找它）
        self.settled = set()      # 定了的：亲身确认过，或模型两次答得一样；不再问   # 模型原本的说法（奖励 / 危险 / 障碍 / 空地）和它觉得是什么

    # 外观：一格里不是背景的像素的颜色
    def _colors(self, img):
        flat = img.reshape(-1, 3)
        vals, counts = np.unique(flat, axis=0, return_counts=True)
        return {tuple(int(x) for x in v): n for v, n in zip(vals, counts)}

    def calibrate(self, world, img_of):
        """先不动看两帧：自己会动的不是我。剩下的候选，朝画面中间按一下（离边远、最安全），看谁跟着走。"""
        f0 = img_of(world)
        cols = self._colors(f0)
        self.bg = max(cols, key=cols.get)
        frames = [f0]
        for _ in range(2):
            grid_sim.step(world, "stay")
            if world.dead:
                return False
            frames.append(img_of(world))
        cand = []
        for col in self._colors(frames[-1]):
            if col == self.bg:
                continue
            ms = [np.all(f == col, axis=2) for f in frames]
            if any((m != ms[0]).any() for m in ms[1:]) or ms[0].sum() < 20:
                continue                       # 自己会动 / 太小：不是我
            n, _ = cv2.connectedComponents(ms[-1].astype(np.uint8))
            if n == 2:                         # 只有一块
                cand.append((col, np.argwhere(ms[-1]).mean(0)))
        Hh, Ww = f0.shape[:2]
        for _ in range(4):
            if not cand:
                return False
            votes = {}
            for col, (y, x) in cand:
                dx, dy = Ww / 2 - x, Hh / 2 - y
                a = ("right" if dx > 0 else "left") if abs(dx) > abs(dy) else ("down" if dy > 0 else "up")
                votes[a] = votes.get(a, 0) + 1
            a = max(votes, key=votes.get)
            before = img_of(world)
            grid_sim.step(world, a)
            if world.dead:
                return False
            after = img_of(world)
            ex, ey = DELTA[a]
            hit = []
            for col, _ in cand:
                m0, m1 = np.all(before == col, axis=2), np.all(after == col, axis=2)
                if not m1.any():
                    continue
                y0, x0 = np.argwhere(m0).mean(0)
                y1, x1 = np.argwhere(m1).mean(0)
                d = (x1 - x0) * ex + (y1 - y0) * ey
                if d > 8 and abs((x1 - x0) * ey) + abs((y1 - y0) * ex) < 2:
                    hit.append((col, d))
            if len(hit) == 1:
                self.me, d = hit[0]
                self.cell = int(round(d))
                self.notes.append(f"认出「我」，一格 {self.cell} 像素")
                return True
            cand = [(c, np.argwhere(np.all(after == c, axis=2)).mean(0)) for c, _ in (hit or cand)
                    if np.all(after == c, axis=2).any()]
        return False

    def grid(self, img):
        """每格的外观。整块一起算（向量化）：颜色压成一个整数，先用整盘的前景比例筛掉空格，只对有东西的格子数颜色。"""
        c = self.cell
        H, W = img.shape[0] // c, img.shape[1] // c
        cells = img[:H * c, :W * c].reshape(H, c, W, c, 3).transpose(0, 2, 1, 3, 4).reshape(H, W, c * c, 3)
        pal = getattr(self, "bgs", None) or [self.bg]                # 背景调色板：每一种都算背景（棋盘格、网格线、星点……）
        c16 = cells.astype(np.int16)
        fg = np.all([np.abs(c16 - np.array(b, np.int16)).sum(3) > 30 for b in pal], axis=0)     # H × W × 像素
        busy = fg.sum(2) > 0.06 * c * c
        code = (cells[..., 0].astype(np.int32) << 16) | (cells[..., 1].astype(np.int32) << 8) | cells[..., 2]
        out = {}
        for y, x in zip(*np.nonzero(busy)):
            vals, n = np.unique(code[y, x][fg[y, x]], return_counts=True)            # 一维去重，比按行去重快得多
            order = np.argsort(-n)
            first = _rgb(vals[order[0]])
            if len(order) > 1 and n[order[1]] >= SECOND_SHARE * n.sum():
                out[(int(x), int(y))] = (first, _rgb(vals[order[1]]))
            else:
                out[(int(x), int(y))] = first
        return out, W, H

    def describe(self, s, objs):
        """给模型看的：外观（设计上的说法）、怎么动、碰过以后的数。"""
        k = self.cls[s]
        n = sum(1 for v in objs.values() if v == s)
        parts = []
        try:
            from .color_names import color_name
            if isinstance(s, tuple):
                parts.append(f"颜色：{color_name(primary(s))}" + (f"，还有{color_name(s[1])}" if isinstance(s[0], tuple) else ""))
        except Exception:
            pass
        if "look" in k:
            parts.append("外观：" + appearance_prior.words(dict(k["look"], n=n)))
        parts.append("开局就在" if k["native"] else "半路突然冒出来")
        if k.get("flash"):
            parts.append("会成片地一下亮一下灭")
        if self.moving(s):
            mb, acc = self.motion.best(s)
            how = {"curve": "走直线或抛物线", "periodic": "来回 / 波浪地走", "homing": "一直朝我拐过来",
                   "habit": "按固定花样走（来回、波浪、反弹或下坠）", "still": "偶尔挪一下"}.get(mb, "乱走")
            tw = k.get("toward", 0) / max(1, k["moves"])
            parts.append("会动，" + how + ("，大多朝我靠近" if tw > 0.6 and mb != "homing" else ""))
        else:
            parts.append("不动")
        cs = {c for c, v in objs.items() if v == s}
        touch = sum(1 for (x, y) in cs if any((x + dx, y + dy) in cs for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))))
        parts.append(f"画面里有 {n} 个" + ("，连成一排或一片" if n >= 3 and touch / max(1, n) > 0.6 else "，零散分布" if n > 1 else "，只有这一个"))
        cyc = next((self.cycle(c) for c, v in objs.items() if v == s and self.cycle(c)), None)
        if cyc:
            others = "、".join(f"约 {cyc['mean'][st]:.1f} 秒" for st in cyc["order"])
            parts.append(f"它在同一格里和别的样子轮流出现（一共 {len(cyc['order'])} 种样子轮换，各持续 {others}；这种样子每次约 {cyc['mean'].get(s, 0):.1f} 秒）")
        x = self.numbers(s)
        if k["n"] >= 0.5:
            got = [f"我碰过它约 {k['n']:.0f} 次"]
            if k["rew"]:
                got.append(f"平均每次 +{k['rew'] / k['n']:.1f} 分")
            if k["dmg"]:
                got.append(f"平均每次掉 {k['dmg'] / k['n']:.1f} 血")
            if k["kill"]:
                got.append(f"其中 {k['kill']:.0f} 次直接没命")
            if k["block"]:
                got.append("往它那走会被挡住")
            if not (k["rew"] or k["dmg"] or k["kill"] or k["block"]):
                got.append("碰了没事也没加分")
            parts.append("，".join(got))
        else:
            parts.append("我还没碰过它")
        if self.use_looks and "look" in k:
            parts.append(f"（按常见游戏的惯例看{self.look_guess(s)[1]}，仅供参考）")
        return "，".join(parts)

    def note(self, text):
        self.log.append(text)
        if self.echo:
            self.echo(text)

    def _real_llm(self, img, objs, head):
        """新东西攒一批，后台问本地模型；不等它，回来了再换上。"""
        from concurrent.futures import ThreadPoolExecutor

        from . import llm_label
        for job in [j for j in self.jobs if j[0].done()]:
            self.jobs.remove(job)
            fut, ids = job
            try:
                res, sec = fut.result()
                for i, s in ids.items():
                    if i in res:
                        role, sure, what = res[i][:3]
                        kind = res[i][3] if len(res[i]) > 3 else {'good': '奖励', 'bad': '危险', 'none': '空地'}[role]
                        if len(res[i]) > 4 and res[i][4]:
                            self.verbs[s] = res[i][4]    # 字幕用：吃到「苹果」、掉进「黑洞」
                        if primary(s) in self.mine:
                            continue                     # 我自己的身子：程序已经知道，模型说什么都不收
                        if kind == "看不出来":             # 模型拒答：先当危险躲着，过一阵再问，不当结论
                            self.asked.discard(s)
                            self.retry[s] = self.clock + RETRY_AFTER
                            self.note(f"模型（{sec:.1f} 秒）：{what or '这个'}看不出来，先躲着，过一会儿再问")
                            continue
                        sure = min(max(sure, 0.5), 0.95)
                        rest = (1 - sure) / 2
                        if s in self.kinds and self.kinds[s] == kind:
                            self.settled.add(s)          # 两次答得一样：定了，不再问
                        self.labels[s] = {r: (sure if r == role else rest) for r in ("good", "bad", "none")}
                        self.kinds[s], self.whats[s] = kind, what
                        self.note(f"模型（{sec:.1f} 秒）：{what} → {kind}")
            except Exception as e:
                self.note(f"模型出错：{e}")
        extra = ""
        if not self.jobs and self.clock - self.last_gain > 80 and self.labels and self.clock - self.last_reask > 80:
            # 好一阵子一分没得：标记多半有错，把亲身经历告诉模型，请它重新判断
            self.last_reask = self.clock
            unsure = {v for v in objs.values() if self.evidence(v) < 1 and v not in self.settled}     # 确认过、定了的不再问
            self.asked -= unsure
            known = [f"「{self.describe(v, objs)}」那种：已确认{ {'good': '是奖励', 'bad': '碰了会死', 'none': '是空地'}[max(self.belief(v), key=self.belief(v).get)] }"
                     for v in set(objs.values()) if v not in unsure]
            extra = (("已经亲身确认的：" + "；".join(known) + "。") if known else "") + (f"已经玩了 {int((self.clock - self.last_gain) * 0.15)} 秒一分都没得，说明之前的判断可能有错（比如把奖励当成了障碍）。"
                     "请结合上面每种东西「碰过没有、碰了怎样」重新判断，没碰过的东西里哪个最可能其实是奖励？")
            if unsure:
                self.note("一直没得分：请模型重新判断")
        if len(self.jobs) < MAX_JOBS:                # 新东西出现就问（看到 SEEN_ASK 帧，排除一闪而过的杂色），不等别的问题问完
            new = [s for s in set(objs.values()) if s not in self.asked and s not in self.settled and (extra or s not in self.labels) and self.cls[s]["seen"] >= SEEN_ASK
                   and not (extra and self.evidence(s) >= 1) and self.clock >= self.retry.get(s, 0)]
            if new:
                c = self.cell
                things, ids = [], {}
                for i, s in enumerate(new, 1):
                    x, y = next(cc for cc, v in objs.items() if v == s)
                    things.append((i, (x * c, y * c, (x + 1) * c, (y + 1) * c), self.describe(s, objs)))
                    ids[i] = s
                    self.asked.add(s)
                if not hasattr(self, "_pool"):
                    self._pool = ThreadPoolExecutor(MAX_JOBS)
                hb = (head[0] * c, head[1] * c, (head[0] + 1) * c, (head[1] + 1) * c)
                full = None                          # 认东西只给游戏画面本身（不靠说明文字猜；真实游戏大多没有说明）；开局看规则才给整个窗口
                if full is not None:                 # 给整个窗口：局部框按游戏区域的位置挪过去
                    ox, oy = self.box[0], self.box[1]
                    mv = lambda b: (b[0] + ox, b[1] + oy, b[2] + ox, b[3] + oy)
                    things = [(i, mv(b), d) for i, b, d in things]
                    hb, frame = mv(hb), full.copy()
                else:
                    frame = img.copy()
                self.jobs.append((self._pool.submit(llm_label.ask, frame, things, hb, 120, extra, getattr(self, "context", ""),
                                                    want_verb=True), ids))
                self.note(f"问模型：{len(things)} 种新东西（后台问，蛇照常跑）")
        asking = bool(self.jobs)
        if self.on_ask and asking != getattr(self, "_asking", False):
            self._asking = asking
            self.on_ask(asking)

    def moving(self, s):
        """大部分时间都在挪的才算会动；偶尔「挪」一下（缩回去又在旁边冒出来）不算。"""
        k = self.cls[s]
        if k.get("flash", 0) >= 1:
            return False                     # 成片闪的是预警区，不是会动的东西
        return k["moves"] >= 2 and k["moves"] >= 0.2 * k["seen"]

    # ---- 每种东西是什么：概率，每一帧都在更新 ----
    PRIOR_STILL = {"good": 0.3, "bad": 0.3, "none": 0.4}    # 不动的东西：好坏不知道
    PRIOR_MOVE = {"good": 0.2, "bad": 0.6, "none": 0.2}     # 会动的东西：先往坏处想

    LABEL_WEIGHT = 1.5     # 模型的标记顶几次亲身经历：经历够多就能推翻它

    def belief(self, s):
        k = self.cls[s]
        tot = k["good"] + k["bad"] + k["none"]
        if s in self.labels:                       # 模型标过：拿它当起点
            lab, wgt = self.labels[s], self.LABEL_WEIGHT
        elif self.use_looks and "look" in k:       # 按业界惯例从外观猜
            lab, wgt = self.look_guess(s)[0], 1.0
        else:
            lab, wgt = (self.PRIOR_MOVE if self.moving(s) else self.PRIOR_STILL), 1.0
        return {r: (k[r] + wgt * lab[r]) / (tot + wgt) for r in lab}

    def look_guess(self, s):
        k = self.cls[s]
        tw = k.get("toward", 0) / max(1, k["moves"])
        return appearance_prior.guess(k["look"], moving=self.moving(s), toward=tw > 0.6, flash=k.get("flash", 0) >= 1,
                           later=not k["native"])

    def _watch_effect(self, s, score):
        """碰过 s、当下没加分：记下当时的得分和平常的得分速度，过 EFFECT_WIN 帧再算多得了多少。"""
        if self.cls[s]["rew"] > 0 or any(x == s and self.clock - t < EFFECT_WIN for x, t, _, _ in self.effects):
            return                                         # 碰了当场就加分的东西不算延后效果（不然之后接着吃的分全算到它头上：混杂）
        hist = [(t, v) for t, v in self.score_hist if self.clock - t <= EFFECT_BASE]
        rate = (hist[-1][1] - hist[0][1]) / max(1, hist[-1][0] - hist[0][0]) if len(hist) > 1 else 0.0
        self.effects.append((s, self.clock, score, rate))

    def new_round(self, best_before):
        """一局开始：高光时刻的计数清零。best_before：开这局之前的最高分（没有就 None）。"""
        self.best_before, self._best_said = best_before, False
        self._chain, self._last_gain, self._sizes = 0, None, []

    def _spot(self):
        """高光发生在哪：「我」（头）此刻在整个窗口里的位置（0–1），给直播画面在那里闪一下。看不出来就不记。"""
        head, c, box, full = (getattr(self, k, None) for k in ("head", "cell", "box", "full"))
        if head is None or not c or box is None or full is None:
            return
        h, w = full.shape[:2]
        SPOT.update(t=time.monotonic(), at=(round((box[0] + (head[0] + 0.5) * c) / w, 4), round((box[1] + (head[1] + 0.5) * c) / h, 4)))

    def _highlights(self, score, d=0.0):
        """分数涨了以后的高光时刻（直播字幕按人格加口气）：这一趟第一次得分、破纪录、一次大爆发、连着得分（每次都紧挨着上一次，连到 3、5、8… 档才算）。
        先数连拿（纪录「最多连拿」每一分都要算），再挑一句说：开张 > 破纪录 > 连着得分。"""
        last = getattr(self, "_last_gain", None)
        self._chain = getattr(self, "_chain", 0) + 1 if last is not None and self.clock - last <= STREAK_GAP else 1
        self._last_gain = self.clock
        if self._chain >= STREAK_TIERS[0]:
            self.max_streak = max(getattr(self, "max_streak", 0), self._chain)
        b = getattr(self, "best_before", None)
        self._spot()
        if not getattr(self, "_first_said", False):
            self._first_said = True
            self.note(f"高光：开张（现在 {score:g}）")
        elif b and score > b and not getattr(self, "_best_said", False):
            self._best_said = True
            self.note(f"高光：破纪录 {score:g}（以前 {b:g}）")
        elif self._big(d):
            self.note(f"高光：一下拿了 {d:g} 分（现在 {score:g}）")
        elif self._chain in STREAK_TIERS:
            self.note(f"高光：连着拿了 {self._chain} 次（现在 {score:g}）")

    def _big(self, d) -> bool:
        """一次得分比这一局平常的大得多（异常高的奖励，任何游戏都通用的高光）；平常的标准随这局的得分记录走。"""
        sizes = getattr(self, "_sizes", [])
        big = d > 0 and len(sizes) >= BIG_GAIN_AFTER and d >= max(BIG_GAIN_MIN, BIG_GAIN_X * float(np.median(sizes)))
        if d > 0:
            self._sizes = (sizes + [d])[-50:]
        return big

    def _settle_effects(self, score, dead):
        """延迟效果归因（delayed credit assignment）：碰过 s 以后的 EFFECT_WIN 帧里，比平常多得的分算 s 的效果。"""
        self.score_hist = (self.score_hist + [(self.clock, score)])[-400:]
        keep = []
        for s, t0, sc0, rate in self.effects:
            if dead:
                continue                                   # 死了：这段不算
            if self.clock - t0 < EFFECT_WIN:
                keep.append((s, t0, sc0, rate)); continue
            gain = (score - sc0) - rate * (self.clock - t0)
            k = self.cls[s]
            k["eff"] = k.get("eff", 0.0) + gain
            k["eff_n"] = k.get("eff_n", 0) + 1
            if gain >= EFFECT_MIN:                         # 碰完以后明显变好：它是好东西（之前记的「没事」改成「好」）
                k["none"] = max(0.0, k["none"] - 0.5)
                k["good"] += 1
                self.note(f"碰过「{self.whats.get(s) or '这种东西'}」以后 {EFFECT_WIN} 帧里多得了 {gain:.1f} 分：它有延后的好处")
        self.effects = keep

    def value_of(self, s):
        """一个目标值多少：立刻得的分 + 延后的效果（都按次数平均）；没碰过的用模型 / 先验的「好」的把握当初值。"""
        k = self.cls[s]
        now = k["rew"] / k["n"] if k["n"] else 0.0
        later = k.get("eff", 0.0) / k["eff_n"] if k.get("eff_n") else 0.0
        if k["n"] or k.get("eff_n"):
            return max(0.1, now + max(0.0, later))
        return max(0.1, self.belief(s)["good"] * UNTESTED)          # 只是猜的「好东西」打折：优先吃亲身确认过的

    def evidence(self, s):
        k = self.cls[s]
        return k["good"] + k["bad"] + k["none"]

    def new_episode(self, explore=False, hp=0):
        self.born = {}                     # 重开时整盘东西一起没了：不算它们的寿命
        self.effects = []                  # 上一局没算完的延后效果作废
        self.prev, self.vel, self.first = None, {}, True
        self.last_score, self.explore = 0, explore
        self.hp_now = self.last_hp = hp
        self.pend_block = None

    # ---- 每种东西的「数」：碰过几次、平均加几分、平均掉几血、直接没命的比例；次数少就往坏处估 ----
    def numbers(self, s):
        k = self.cls[s]
        n = k["n"]
        b = self.belief(s)
        prior_kill = 0.15 + 0.5 * b["bad"]          # 没碰过：按先验 / 模型标记往坏处想
        kill = (k["kill"] + prior_kill) / (n + 1)
        dmg = (k["dmg"] + 1.0 * b["bad"]) / (n + 1)
        rew = k["rew"] / n if n else 0.0
        return {"n": n, "rew": rew, "dmg": dmg, "kill": kill, "block": k["block"]}

    def scared_of(self, s):
        """这东西现在碰不碰得起：直接没命的可能大，或者掉的血 ≥ 剩下的血，就碰不起。"""
        x = self.numbers(s)
        if x["kill"] >= 0.25:
            return True
        if self.hp_now:
            return x["dmg"] >= self.hp_now - 0.5
        return x["dmg"] > 0.3

    def track_cycles(self, g):
        """盯住每一格的样子变化：同一格在几种样子之间来回变 = 一个按时间变化的东西（地刺、定时激光、压板……）。"""
        now = time.monotonic()
        for c in set(g) | set(self.cell_sig):
            new, old = g.get(c), self.cell_sig.get(c)
            if new == old:
                continue
            if old is not None and new is not None and primary(old) not in self.mine and primary(new) not in self.mine \
                    and primary(old) != self.me and primary(new) != self.me:
                self.flips.setdefault(c, []).append((now, old, new))
                self.flips[c] = self.flips[c][-CYCLE_KEEP:]
            self.cell_sig[c] = new

    def cycle(self, c):
        """这一格的节奏：{样子: 平均持续秒数}、轮换顺序、现在是哪种、已经过了多久。看到的轮换不够就 None。"""
        fl = self.flips.get(c, [])
        if len(fl) < CYCLE_MIN_FLIPS or time.monotonic() - fl[-1][0] > 3 * CYCLE_STALE:
            return None
        dur = {}
        for (t0, _, a), (t1, b, _) in zip(fl, fl[1:]):
            if a == b:
                dur.setdefault(a, []).append(t1 - t0)
        order = [new for _, _, new in fl[-len(dur) - 1:]] if dur else []
        states = list(dict.fromkeys(new for _, _, new in fl))
        if len(states) < 2 or len(states) > 4 or any(st not in dur for st in states):
            return None
        mean = {st: sum(v) / len(v) for st, v in dur.items()}
        seq = []                                         # 轮换顺序：从最近几次变化里取
        for _, _, new in fl:
            if new in seq:
                seq = seq[seq.index(new) + 1:] + seq[:seq.index(new) + 1]
            else:
                seq.append(new)
        return {"mean": mean, "order": seq, "now": fl[-1][2], "since": time.monotonic() - fl[-1][0]}

    def timed(self, c, danger):
        """换成模拟器的定时陷阱 (周期几步, 相位, 危险几步)：danger = 哪几种样子是危险的。"""
        cy = self.cycle(c)
        if not cy:
            return None
        order, mean, tick = cy["order"], cy["mean"], max(0.05, self.tick_s)
        if not any(st in danger for st in order) or all(st in danger for st in order):
            return None
        i = order.index(cy["now"]) if cy["now"] in order else 0
        rot = order[i:] + order[:i]                      # 从现在这种样子开始往后排
        period = sum(mean[st] for st in order)
        P = max(2, round(period / tick))
        k = 0                                            # 危险那一段在 rot 里从哪开始
        if rot[0] in danger:
            back = 0                                     # 现在就危险：往前找这一段危险是从哪开始的
            j = len(order) - 1
            while order[(i + j) % len(order)] in danger and back < len(order) - 1:
                back += 1; j -= 1
            first = (i - back) % len(order)
            run = []
            m = first
            while order[m % len(order)] in danger and len(run) < len(order):
                run.append(order[m % len(order)]); m += 1
            on = sum(mean[st] for st in run)
            into = sum(mean[order[(first + q) % len(order)]] for q in range(back)) + cy["since"]
            phase = round(into / tick)
        else:
            wait = mean[rot[0]] - cy["since"]
            k = 1
            while rot[k % len(rot)] not in danger:
                wait += mean[rot[k % len(rot)]]; k += 1
            run = []
            while rot[k % len(rot)] in danger and len(run) < len(rot):
                run.append(rot[k % len(rot)]); k += 1
            on = sum(mean[st] for st in run)
            phase = (P - max(0, round(wait / tick) - CYCLE_MARGIN)) % P   # 留一步余量：早一步当它危险
        return P, phase, min(P - 1, max(1, round(on / tick) + CYCLE_MARGIN))

    def track_life(self, g):
        """每个东西什么时候冒出来、没被碰就自己消失时活了多久——估计「再不去就没了」。"""
        here = {(c, s) for c, s in g.items()}
        head = getattr(self, "head", None)
        for key in list(self.born):
            if key not in here:
                c, s = key
                now = g.get(c)
                mine_now = now is not None and (primary(now) == self.me or primary(now) in self.mine)   # 那一格现在是我的头 / 身子：被我吃掉的
                near = head is not None and abs(c[0] - head[0]) + abs(c[1] - head[1]) <= 2
                gone = self.gone.setdefault(s, [0, 0])                            # [被我吃掉 / 碰掉, 自己消失]
                gone[0 if (mine_now or near) else 1] += 1
                if mine_now or near:
                    self.last_eaten = (self.clock, s)   # 字幕「吃到「苹果」」：分数晚几帧才到时，靠它知道刚吃的是什么
                if not (mine_now or near) and self.clock - self.born[key] > 3:   # 只有离我远、自己没的才算它的寿命
                    self.life.setdefault(s, []).append(self.clock - self.born[key])
                    self.life[s] = self.life[s][-6:]
                del self.born[key]
        for key in here:
            self.born.setdefault(key, self.clock)

    def perceive(self, img):
        g, W, H = self.grid(img)
        self.track_cycles(g)
        self.track_life(g)
        me = [c for c, s in g.items() if primary(s) == self.me]
        if not me:
            return None
        head = me[0]
        objs = {c: s for c, s in g.items() if primary(s) != self.me and primary(s) not in self.mine}
        if self.pend_block and head == self.pend_block[0]:
            s0 = self.pend_block[1]                  # 往它那走，结果原地没动、也没掉血：它挡路
            if s0 in self.cls and not self.moving(s0):
                self.cls[s0]["block"] += 1
                self.cls[s0]["none"] += 0.5
        self.pend_block = None
        for s in set(objs.values()):
            if s not in self.cls:
                self.cls[s] = {"moves": 0, "native": self.first, "seen": 0, "good": 0.0, "bad": 0.0, "none": 0.0,
                               "n": 0.0, "rew": 0.0, "dmg": 0.0, "kill": 0.0, "block": 0.0}
            self.cls[s]["seen"] += 1
            if "look" not in self.cls[s]:
                cs = [c for c, v in objs.items() if v == s]
                self.cls[s]["look"] = appearance_prior.measure(img, self.cell, cs, primary(s), self.bg)
            elif self.cls[s]["seen"] == 5:      # 多看几帧再量一次数量和排列（开局有的还没出全）
                cs = [c for c, v in objs.items() if v == s]
                f = appearance_prior.measure(img, self.cell, cs, primary(s), self.bg)
                self.cls[s]["look"].update(n=f["n"], joined=f["joined"])
        # 截下新东西问模型；控制器不等，回来了再换上
        self.clock += 1
        if self.ask:
            for s in set(objs.values()):
                if s not in self.labels and s not in self.pending:
                    # 一次问完：这一帧新冒出来的东西一起问，等一次（同一批的回来时间一样）
                    self.pending[s] = self.batch_due if self.batch_due > self.clock else self.clock + self.delay
                    self.batch_due = self.pending[s]
            for s, due in list(self.pending.items()):
                if self.clock >= due:
                    self.labels[s] = self.ask(s)
                    del self.pending[s]
        vel = {}
        if self.prev is not None:
            for s in set(objs.values()):
                now = [c for c, v in objs.items() if v == s]
                before = [c for c, v in self.prev.items() if v == s]
                gone = [c for c in before if c not in now]
                steady = abs(len(now) - len(before)) <= 2      # 一大片同时亮、同时灭的不是「在动」
                if abs(len(now) - len(before)) >= 3:
                    self.cls[s]["flash"] = self.cls[s].get("flash", 0) + 1   # 成片地亮、灭：要炸的区域
                for c in now:
                    if c in before:
                        vel[c] = (0, 0)
                        continue
                    near = [p for p in gone if max(abs(p[0] - c[0]), abs(p[1] - c[1])) <= 2]
                    if near and steady:
                        p = min(near, key=lambda p: abs(p[0] - c[0]) + abs(p[1] - c[1]))
                        gone.remove(p)
                        vel[c] = (c[0] - p[0], c[1] - p[1])
                        self.cls[s]["moves"] += 1
                        if self.prev_head and abs(c[0] - self.prev_head[0]) + abs(c[1] - self.prev_head[1]) < \
                                abs(p[0] - self.prev_head[0]) + abs(p[1] - self.prev_head[1]):
                            self.cls[s]["toward"] = self.cls[s].get("toward", 0) + 1
        # 轨迹：每个东西最近几帧在哪；上一帧各种运动方式的预测，这一帧对答案
        newhist = {}
        if self.prev is not None:
            back = {c: (c[0] - v[0], c[1] - v[1]) for c, v in vel.items()}
            for c, s in objs.items():
                p0 = back.get(c)
                if p0 is not None and p0 in self.hist:
                    newhist[c] = (self.hist[p0] + [c])[-14:]
                    motion_model.HABITS.learn(s, newhist[c])
                    for m, guess in self.pred.get(p0, {}).items():
                        if m == "homing":      # 追踪：它是朝「我走完这一步以后」的位置拐的
                            guess = (motion_model.predict("homing", self.hist[p0], head, 1) or [None])[0]
                        self.motion.record(s, m, guess == c)
                else:
                    newhist[c] = [c]
        else:
            newhist = {c: [c] for c in objs}
        self.hist = newhist
        self.pred = {}
        for c, s in objs.items():
            if self.cls[s]["moves"] >= 1 and len(newhist[c]) >= 2:
                self.pred[c] = {m: (motion_model.predict(m, newhist[c], head, 1, s) or [None])[0] for m in motion_model.MODELS}
        old_vel, self.vel = self.vel, vel
        self.prev_head = head
        if self.real_llm:
            self._real_llm(img, objs, head)
        self.prev, self.first, self.head, self.objs = objs, False, head, objs

        # 拿不准的东西，挑一种去试：开头几局（能重来）连会动的也试；之后只在闲着时试不动的
        if self.trying is not None and (self.trying not in set(objs.values()) or self.evidence(self.trying) >= 2):
            self.trying = None
        known_good = any(self.cls[v]["rew"] > 0 and self.belief(v)["good"] >= 0.5 for v in set(objs.values()))
        if self.trying is None and not known_good:   # 风险敏感的探索：已经有亲身确认过的奖励在场，就不去试不确定的东西
            todo = {}
            for s in set(objs.values()):
                k = self.cls[s]
                if s in self.labels and self.labels[s]["bad"] >= 0.7:
                    continue                       # 模型说危险：不拿命去试（标成空地 / 奖励的，碰一下不亏，去确认）
                if (self.ask or self.real_llm) and self.wait_label and s not in self.labels and not (s in self.retry and not self.moving(s)):
                    continue                       # 标记还没回来：先当危险躲着，等标记；模型答「看不出来」的不动的东西除外，亲身去试（exploration）
                if k["seen"] >= 3 and self.evidence(s) < 2 and (k["native"] or self.moving(s)) and not k.get("flash") and (self.explore or not self.moving(s) or self.hp_now >= 3):
                    todo[s] = (self.evidence(s), sum(1 for v in objs.values() if v == s))
            if todo:
                self.trying = min(todo, key=todo.get)

        walls, pits, goals, enemies, zones = set(), set(), [], [], []
        timed = {}
        for c in objs:
            cy = self.cycle(c)
            if cy:
                danger = {st for st in cy["order"] if self.fixed.get(st) in ("bad", "wall")
                          or (self.fixed.get(st) is None and self.belief(st)["bad"] >= 0.45)}
                t = self.timed(c, danger)
                if t:
                    timed[c] = t
        for c, s in objs.items():
            if c in timed:
                continue                            # 时变危险：交给推演按时间判断，不当成一直危险
            fixed = self.fixed.get(s)               # 标注来源优先：确认过的角色不再走推测规则（闪现过的墙不是炸弹区）
            if fixed == "wall":
                walls.add(c); continue
            if fixed == "bad":
                pits.add(c); continue
            if fixed == "good" and s != self.trying:
                goals.append(c); continue
            if fixed == "none":
                continue
            p, k = self.belief(s), self.cls[s]
            mv = self.moving(s)
            if (self.ask or self.real_llm) and self.wait_label and s not in self.labels and self.evidence(s) == 0 \
                    and s != self.trying and not mv:
                walls.add(c); continue                # 不认识的（模型还没回答、没碰过、记忆里没有）：先当障碍绕开，等判断
            if (k.get("flash", 0) >= 1 or not k["native"]) and not mv and p["good"] < 0.5:
                zones.append(c)                                                   # 半路冒出来、不动：要炸的区域，离开
            elif s == self.trying and (self.explore or not mv):
                goals.append(c)                                                  # 正在试它
            elif p["bad"] >= 0.45 or (self.cls[s]["n"] >= 1 and self.scared_of(s)):
                if mv:
                    m_best, acc = self.motion.best(s)
                    path = motion_model.predict(m_best, self.hist.get(c, [c]), head, 6, s) if m_best and acc >= 0.7 else None
                    if path and m_best == "homing":
                        e = Enemy(c[0], c[1], "homing", 0, 0, 20)              # 追踪：前瞻搜索时让它一直朝我拐
                        e.sure = acc
                        enemies.append(e)
                    elif path:
                        e = Enemy(c[0], c[1], "path", 0, 0, 0, tuple(path))    # 按它自己的运动规律往下推
                        e.sure = acc
                        enemies.append(e)
                    else:
                        enemies.append(Enemy(c[0], c[1], "chase"))                  # 套不准：当乱走的追兵
                elif not k["native"] and self.evidence(s) == 0:
                    zones.append(c)                                               # 半路冒出来、不动：要炸的区域
                else:
                    pits.add(c)
            elif p["good"] >= 0.5:
                goals.append(c)                                                   # 奖励（会动的也算）
            elif k["block"] >= 1 and k["dmg"] == 0 and k["kill"] == 0:
                walls.add(c)                                                      # 挡路的
            elif p["none"] >= 0.5:
                pass                                                              # 空地
            elif not k["native"] and not mv and self.evidence(s) == 0:
                zones.append(c)
            else:
                walls.add(c)                                                      # 拿不准：先别碰
        if goals:
            val = {c: self.numbers(objs[c])["rew"] if c in objs else 0 for c in goals}
            top = max(val.values())
            if top > 0:
                goals = [c for c in goals if val[c] >= 0.4 * top or val[c] == 0]   # 奖励按大小挑：大的优先
        if zones:
            near = sum((head[0] + dx, head[1] + dy) in zones for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))
            if near >= 2:
                zones.append(head)      # 我脚下被「我」挡住看不见：四周都是预警区，脚下多半也是
            enemies.append(Enemy(zones[0][0], zones[0][1], "bomb", 0, 0, 1, tuple(zones)))
        # 保险：危险的会动的东西，下一帧可能到的格子（它周围一圈）都先别踩——它什么时候拐弯猜不准
        reach = set()
        for e in enemies:
            if e.kind in ("chase", "bullet") or (e.kind == "path" and getattr(e, "sure", 0) < 0.9):
                for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
                    reach.add((e.x + dx, e.y + dy))
        reach.discard(head)
        free_ways = [(head[0] + dx, head[1] + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
        free_ways = [c for c in free_ways if 0 <= c[0] < W and 0 <= c[1] < H and c not in walls and c not in pits]
        if any(c not in reach for c in free_ways):
            pits = pits | (reach - set(goals))
        w = World(W, H, walls, [head], goals, enemies, rng=random.Random(0), goal_kind="coin")
        w.pits = pits
        w.spikes = timed
        w.goal_vals = {c: self.value_of(objs[c]) for c in goals if c in objs}        # 每个目标值多少（按效用选目标）
        w.goal_left = {}                                                              # 还能存在几步（会自己消失的东西）
        for c in goals:
            s = objs.get(c)
            eaten, vanished = self.gone.get(s, (0, 0))
            if len(self.life.get(s, ())) >= 2 and (c, s) in self.born and vanished > eaten:   # 生存分析：大多是自己消失的才算期限
                left = sorted(self.life[s])[len(self.life[s]) // 2] - (self.clock - self.born[(c, s)])
                if left > 0:                                                   # 已经活过估计寿命：估计不适用于它，不算期限
                    w.goal_left[c] = left
        return w

    def after(self, move, img, score, dead, hp=0):
        """这一帧发生了什么：分数变了多少、血变了多少、没命没有——记在刚碰到我的那些东西头上（按次数平均）。"""
        if move is None or self.prev is None:
            return
        tx, ty = self.head[0] + DELTA[move][0], self.head[1] + DELTA[move][1]
        cands = []
        for c, s in self.prev.items():
            v = self.vel.get(c)
            nxt = (c[0] + v[0], c[1] + v[1]) if v else None
            if c == (tx, ty) or nxt == (tx, ty) or c == self.head or \
                    (v is None and self.moving(s) and max(abs(c[0] - tx), abs(c[1] - ty)) <= 1):
                cands.append(s)
        self._settle_effects(score, dead)
        d_score = score - self.last_score
        d_hp = (hp - self.last_hp) if (self.last_hp and not dead) else 0
        if d_score > 0:
            ev = "good"
            self.last_gain = self.clock
            if not [x for c, x in self.prev.items() if c == (tx, ty)]:
                # 分数是认字读的，会晚几帧：功劳记给最近几步内踩过的东西，撤掉当时记的「没事」
                cur = getattr(self, "objs", {}) or {}
                late = [(t, x) for t, x in self.touched if self.clock - t <= 12
                        and not any(v == x and abs(c[0] - tx) + abs(c[1] - ty) <= 1 for c, v in cur.items())]   # 只记给碰过以后真的没了的（被吃掉的）：坑、墙不会消失
                if late:
                    t0, x = late[-1]
                    k = self.cls[x]
                    k["none"] = max(0.0, k["none"] - 0.5)
                    k["good"] += 1
                    k["rew"] += d_score
                    self.touched = [(t, y) for t, y in self.touched if t != t0]
                    self.effects = [e for e in self.effects if e[0] != x]   # 分数是晚到的当场分：撤掉对它的延后观察
                    self.note(f"分数涨了 {d_score:g}（现在 {score:g}）：记给 {self.whats.get(x) or ''}｜{self.verbs.get(x, '')}")
                    self._highlights(score, d_score)
                    self.last_score, self.last_hp, self.hp_now = score, hp, hp
                    return
        elif dead or d_hp < 0:
            ev = "bad"
        else:
            ev = "none"
        if ev == "none":     # 「碰了没事」只记真的踩上去的那个不动的东西；从旁边经过没撞上不算
            cands = [s for c, s in self.prev.items() if c == (tx, ty) and not self.moving(s)]
            if cands:
                self.touched = (self.touched + [(self.clock, cands[0])])[-20:]
                self._watch_effect(cands[0], score)           # 当下没加分：看接下来一段时间局面有没有变好（延迟效果）
            if cands and move != "stay":
                self.pend_block = (self.head, cands[0])     # 下一帧看：要是没走过去，就是被挡住了
        if ev == "bad":
            movers = [x for x in cands if self.moving(x)]
            if movers:
                cands = movers               # 身边有会动的：多半是它撞的
            else:
                cands = [x for x in cands if self.cls[x]["block"] < 1] or cands   # 确认挡路的不背锅
        share = 1.0 / max(1, len(set(cands)))
        for s in set(cands):
            k = self.cls[s]
            before = max(self.belief(s), key=self.belief(s).get)
            k[ev] += share if ev != "none" else 0.5
            if ev != "none" or move != "stay":
                k["n"] += share
                k["rew"] += max(0, d_score) * share
                k["dmg"] += max(0, -d_hp) * share
                k["kill"] += (1.0 if dead else 0.0) * share
            after = max(self.belief(s), key=self.belief(s).get)
            if after != before or self.evidence(s) <= 1:
                self.notes.append({"good": "奖励", "bad": "危险", "none": "空地"}[after])
        who = next((s for s in cands if self.whats.get(s)), None)
        if who is None and ev == "good":   # 分数晚几帧才到，那一格已经空了：字幕用刚被我吃掉的那样（只用来说话，不改学到的）
            t, x = getattr(self, "last_eaten", (-99, None))
            if x is not None and self.clock - t <= 12 and self.whats.get(x):
                who = x
            else:
                who = next((x for t, x in reversed(getattr(self, "touched", [])) if self.clock - t <= 12 and self.whats.get(x)), None)
        named, verb = (self.whats.get(who), self.verbs.get(who, "")) if who is not None else ("", "")
        if ev == "good":                                   # 字幕：吃到「苹果」，+1（动词跟着那样东西走）
            self.note(f"分数涨了 {d_score:g}（现在 {score:g}）：记给 {named}｜{verb}")
            self._highlights(score, d_score)
        if dead and not getattr(self, "_said_dead", False):
            self.note(f"这局没命了：碰到 {named}｜{verb}")
        self._said_dead = bool(dead)
        self.last_score, self.last_hp, self.hp_now = score, hp, hp

    def choose(self, est):
        """前瞻搜索选方向；要是哪条路都要命，就挑「最碰得起」的那条（掉血最少、最不可能没命）。"""
        m, f = lookahead.decide(est)
        if not self.hp_now:
            return m, f
        sc = {a: lookahead.rollout(est, a, "none") for a in grid_sim.moves(est)}
        if max(sc.values()) > -90:
            return m, f
        def loss(a):
            t = (self.head[0] + DELTA[a][0], self.head[1] + DELTA[a][1])
            s = self.objs.get(t)
            if s is None:
                return 0.5
            x = self.numbers(s)
            return x["kill"] * 100 + x["dmg"]
        return min(sc, key=loss), f


ROLE = {"coin": "good"}     # 假装的模型知道的「真相」：只有金币是奖励，别的都危险


def mock_llm(skin, acc, rng):
    kind_of = {v[0]: k for k, v in skin.look.items()}

    def ask(sig):
        truth = ROLE.get(kind_of.get(sig, ""), "bad")
        role = truth if rng.random() < acc else rng.choice([r for r in ("good", "bad", "none") if r != truth])
        return {r: (0.8 if r == role else 0.1) for r in ("good", "bad", "none")}
    return ask


def evaluate_from_pixels(game, episodes=30, ticks=200, watch=False, seed=0, skin_seed=7, llm=None, wait=False, delay=70, rule=None,
                style="random", use_looks=True):
    from . import renderer
    from . import rule_randomizer as R
    skin = Skin(random.Random(skin_seed + sum(map(ord, game))), style)
    per = EntityModel()
    per.use_looks = use_looks
    motion_model.HABITS.table.clear()
    if llm is not None:
        per.ask = mock_llm(skin, llm, random.Random(seed + 99 + sum(map(ord, game))))
        per.wait_label = wait
        per.delay = delay
    deaths = score = 0
    late, early = [], []           # 学会以后（后 2/3 局）/ 刚开始（前 1/3 局）
    for ep in range(episodes):
        w = grid_sim.make(game, random.Random(seed * 1000 + ep))
        if rule:
            R.apply(w, rule)
        per.new_episode(explore=ep < episodes // 3, hp=w.hp)
        if per.cell is None and not per.calibrate(w, skin.render):
            deaths += w.dead
            continue
        for t in range(ticks):
            img = skin.render(w)
            est = per.perceive(img)
            if est is None:
                break
            m, f = per.choose(est)
            if watch:
                show = cv2.resize(img, None, fx=max(1, 30 // skin.cell), fy=max(1, 30 // skin.cell), interpolation=cv2.INTER_NEAREST)
                renderer.show(show, "只看画面")
                k = cv2.waitKey(80) & 0xFF
                if k == 27:
                    raise SystemExit
            grid_sim.step(w, m, f)
            per.after(m, skin.render(w), w.score, w.dead, w.hp)
            if w.dead or w.won:
                break
        deaths += w.dead
        score += w.score
        (late if ep >= episodes // 3 else early).append((w.dead, w.score))
    learned = []
    for c, k in per.cls.items():
        if per.evidence(c) >= 1:
            b = per.belief(c)
            r = max(b, key=b.get)
            x = per.numbers(c)
            what = []
            if x["rew"]:
                what.append(f"平均+{x['rew']:.1f}分")
            if per.cls[c]["dmg"]:
                what.append(f"平均-{per.cls[c]['dmg'] / max(1, x['n']):.1f}血")
            if per.cls[c]["kill"]:
                what.append(f"没命{per.cls[c]['kill'] / max(1, x['n']):.0%}")
            if x["block"]:
                what.append("挡路")
            mb, acc = per.motion_model.best(c)
            how = ""
            if per.moving(c) and mb:
                how = f"，动法={ {'curve': '直线/抛物线', 'periodic': '来回/波浪', 'homing': '追踪', 'habit': '按习惯（来回/波浪/反弹/重力）', 'still': '基本不动'}[mb] }（准{acc:.0%}）"
            learned.append(f"{'会动的' if per.moving(c) else '不动的'}（碰{x['n']:.0f}次{how}）" + ("、".join(what) or "没事"))
    ld = sum(d for d, _ in late) / max(1, len(late))
    ls = sum(x for _, x in late) / max(1, len(late))
    ed = sum(d for d, _ in early) / max(1, len(early))
    return (deaths / episodes, score / episodes, learned, ld, ls, ed)


if __name__ == "__main__":
    from . import evaluate
    args = [a for a in sys.argv[1:] if a != "--watch"]
    gs = args or ["collect", "chase", "dodge", "whack", "highway", "haunted", "runaway", "bullet_hell", "pacman"]
    if "--watch" in sys.argv:
        for g in gs:
            evaluate_from_pixels(g, episodes=3, watch=True)
        raise SystemExit
    known = evaluate.play(lambda w, r: lookahead.decide(w), gs)
    print(f"{'游戏':12s}| {'知道标签':^12s}| {'自己试：前10局死 / 后20局死、分':^26s}| {'加模型标记(八成对)：同上':^26s}")
    for g in gs:
        a = evaluate_from_pixels(g)
        b = evaluate_from_pixels(g, llm=0.8)
        print(f"{g:12s}| 死{known[g][0]:4.0%} 分{known[g][1]:5.1f} | {a[5]:4.0%} / {a[3]:4.0%} {a[4]:5.1f}            "
              f"| {b[5]:4.0%} / {b[3]:4.0%} {b[4]:5.1f}", flush=True)
