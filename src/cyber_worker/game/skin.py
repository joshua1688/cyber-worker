"""皮肤：游戏换了配色时，按颜色关系认回同一种东西。"""

import colorsys

import cv2
import numpy as np

from . import grid_sim
from .grid_sim import World

SHAPES = ["square", "circle", "diamond", "cross", "ring", "triangle"]


KINDS = ["wall", "me", "coin", "chase", "patrol", "fall", "lane", "turret", "bullet", "warn", "hot", "pit", "spike", "wave", "arc", "homing", "emitter"]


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
