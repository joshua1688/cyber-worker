"""录像里的截图效果：两束光绕着要截的那块跑，截下时框里闪一下白，缩成小图飞到右下角。
和直播页 static/assistant/shot-frame.js 画的一样，时长、颜色、粗细都对着改。周围不变暗。

ShotFrame 在主进程跟着操作走，出这一刻的状态；draw 在录像子进程照状态画。"""
from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np

GREEN, BLUE = (47, 201, 142), (53, 190, 235)
REACH = 0.5           # 光标先游到左上角（秒），到了才开始拉框
GROW = 0.6            # 从左上角拉到右下角（秒），光标在右下角带着
PULL_STEPS = 12       # 光标的路线每段取几个点
START = (0.18, 0.86)  # 还没有光标时从画面的哪里出来
SPEED = 0.42          # 一秒绕几圈
TAIL = 0.34           # 光尾占一圈的多少
HEAD = 0.1            # 光头前面淡出的一小段
LINE, BEAM = 3.5, 5.0  # 边框多粗、光头比边框再粗多少（1920 宽的画面上）
GLOW, BLUR = 9.0, 9.0  # 光晕比光粗多少、糊多少
RADIUS = 14.0
FLASH, OUT_AT, OUT = 0.3, 0.25, 0.3       # 闪白多久；闪了多久以后框开始淡出、淡多久
FLY_AT, FLY, SAID_AT, GONE = 0.25, 0.6, 0.8, 0.35  # 小图：几时起飞、飞多久、几时写「截好了」、淡多久
SHOWN = FLY_AT + FLY + 5.0  # 落到角上以后停 5 秒，长图短图一样
THUMB, THUMB_TALL = 0.16, 0.3  # 小图最宽、最高占画面的多少
LONG_TALL, LONG_WIDE = 0.55, 0.05  # 长图：最高、最窄占画面的多少；再长就只露出最后一截
STALE = 120.0         # 框亮了这么久还没有下文：不画了


class ShotFrame:
    """跟着 frame / shutter 两种操作走。"""

    def __init__(self, pics: Path | None = None) -> None:
        self.pics, self.pic = pics, ""  # 截图都存在哪；这次拼好的长图
        self.box: list[float] | None = None
        self.t = self.seen = 0.0
        self.shot: float | None = None  # 按快门的时刻（可以在后面一点）
        self.screens, self.n = 0.0, 0

    def add(self, o: dict, now: float) -> None:
        box = o.get("box")
        if not box:
            if o.get("kind") == "frame":  # 没有框的 shutter：截的不在直播画面上，只响一声
                self.box = None
            return
        if o.get("kind") == "frame" and (self.box is None or self.shot is not None):
            self.t, self.shot, self.pic = now + REACH, None, ""
        self.box, self.seen = list(box), now
        self.screens = float(o.get("screens") or 0.0) or (self.screens if o.get("kind") == "shutter" else 0.0)
        if o.get("kind") == "shutter":
            self.shot, self.n = float(o.get("t") or now), int(o.get("n") or 0)
            self.pic = str(self.pics / o["pic"]) if self.pics is not None and o.get("pic") else ""

    def state(self, now: float) -> dict | None:
        done = None if self.shot is None else now - self.shot
        if self.box is None or (done is not None and done > SHOWN + GONE) or (done is None and now - self.seen > STALE):
            self.box = None
            return None
        return {"box": self.box, "t": round(now - self.t, 3), "shot": None if done is None or done < 0 else round(done, 3),
                "screens": self.screens, "n": self.n, "pic": self.pic}


def _clip(x: float) -> float:
    return max(0.0, min(1.0, x))


def _smooth(x: float) -> float:
    x = _clip(x)
    return x * x * (3 - 2 * x)


def pull_path(start: tuple[float, float], box: list[float]) -> list[tuple[float, float, float]]:
    """光标的路线 [(x, y, 第几秒)]：游到框的左上角，再和框一起拉到右下角；快占满画面的（整个窗口）停在中间。"""
    x0, y0, x1, y1 = box
    whole = x1 - x0 > 0.9
    to = ((x0 + x1) / 2, (y0 + y1) / 2) if whole else (x0, y0)
    out = [(*start, 0.0)]
    for i in range(1, PULL_STEPS + 1):
        k = _smooth(i / PULL_STEPS)
        out.append((start[0] + (to[0] - start[0]) * k, start[1] + (to[1] - start[1]) * k, REACH * i / PULL_STEPS))
    for i in range(1, 0 if whole else PULL_STEPS + 1):
        k = 1 - (1 - i / PULL_STEPS) ** 3  # 和 grown 一个快慢
        out.append((x0 + (x1 - x0) * k, y0 + (y1 - y0) * k, REACH + GROW * i / PULL_STEPS))
    return out


def grown(box: tuple[float, float, float, float], t: float, wide: float) -> tuple[float, float, float, float]:
    """框长出来：小块从左上角拉开，快占满画面的从里往外放大一点。"""
    x, y, w, h = box
    k = 1 - (1 - _clip(t / GROW)) ** 3
    if w > wide * 0.9:
        k = 0.92 + 0.08 * k
        return x + w * (1 - k) / 2, y + h * (1 - k) / 2, w * k, h * k
    return x, y, w * k, h * k


def outline(x: float, y: float, w: float, h: float, r: float, n: int) -> tuple[np.ndarray, float]:
    """圆角框一圈等距的 n 个点（从左上角顺时针）和周长：按周长走，长边短边上一样快。"""
    q, a, b = math.pi * r / 2, w - 2 * r, h - 2 * r
    total = 2 * (a + b) + 4 * q
    d = np.arange(n) / n * total
    out = np.zeros((n, 2))
    at = 0.0
    corners = ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180))
    starts = ((x + r, y, 1, 0, a), (x + w, y + r, 0, 1, b), (x + w - r, y + h, -1, 0, a), (x, y + h - r, 0, -1, b))
    for (sx, sy, dx, dy, size), (cx, cy, turn) in zip(starts, corners, strict=True):
        m = (d >= at) & (d < at + size)
        out[m] = np.stack([sx + dx * (d[m] - at), sy + dy * (d[m] - at)], 1)
        at += size
        m = (d >= at) & (d < at + q)
        ang = np.radians(turn) + (d[m] - at) / max(r, 1e-6)
        out[m] = np.stack([cx + r * np.cos(ang), cy + r * np.sin(ang)], 1)
        at += q
    return out, total


def beams(n: int, t: float) -> tuple[np.ndarray, np.ndarray]:
    """一圈上每一点有多亮、归哪束光（0 绿、1 蓝）：两束隔着半圈一起跑。"""
    u = (t * SPEED - np.arange(n) / n) % 1.0 * 2
    which, u = np.floor(u).astype(int) % 2, u % 1.0
    lead = np.clip((u - (1 - HEAD)) / HEAD, 0, 1)
    lead = lead * lead * (3 - 2 * lead)
    which = np.where(u > 1 - HEAD, 1 - which, which)  # 光头前面那一小段是后一圈的开头，颜色跟着它的光头
    return np.maximum(np.clip(1 - u / TAIL, 0, 1) ** 1.6, lead), which


def _regions(x: float, y: float, w: float, h: float, m: int, W: int, H: int) -> list[tuple[int, int, int, int]]:
    """只处理边框这一圈：上下两条、左右两条（互不重叠）；框太小就整块。"""
    x0, y0, x1, y1 = int(x) - m, int(y) - m, int(x + w) + m, int(y + h) + m
    if w < 4 * m or h < 4 * m:
        rows = [(x0, y0, x1, y1)]
    else:
        a, b = y0 + 2 * m, y1 - 2 * m
        rows = [(x0, y0, x1, a), (x0, b, x1, y1), (x0, a, x0 + 2 * m, b), (x1 - 2 * m, a, x1, b)]
    cut = [(max(0, p), max(0, q), min(W, r), min(H, s)) for p, q, r, s in rows]
    return [c for c in cut if c[2] > c[0] and c[3] > c[1]]


def _over(rgb: np.ndarray, layer: np.ndarray) -> np.ndarray:
    """预乘过透明度的一层叠上去。"""
    keep = 255 - layer[:, :, 3:].astype(np.uint16)
    return (layer[:, :, :3] + (rgb * keep + 127) // 255).clip(0, 255).astype(np.uint8)


def _border(rgb: np.ndarray, x: float, y: float, w: float, h: float, t: float, a: float, s: float) -> None:
    H, W = rgb.shape[:2]
    r = min(RADIUS * s, w / 2, h / 2)
    if w < 8 * s or h < 8 * s:
        return
    n = max(60, int(2 * (w + h) / max(3.0, 7 * s)))
    pts, _ = outline(x, y, w, h, r, n)
    bright, which = beams(n, t)
    ring = np.round(pts * 16).astype(np.int32)
    ends = np.roll(ring, -1, axis=0)
    size = lambda v: max(1, round(v * s))  # noqa: E731
    ink = lambda c, al: (*(float(v * al) for v in c), 255.0 * al)  # noqa: E731
    m, edge = int((LINE + BEAM + GLOW + 2 * BLUR) * s) + 2, int(2 * BLUR * s) + 1
    for x0, y0, x1, y1 in _regions(x, y, w, h, m, W, H):
        ox, oy = x0 - edge, y0 - edge
        shape = (y1 - y0 + 2 * edge, x1 - x0 + 2 * edge, 4)
        glow, core = np.zeros(shape, np.uint8), np.zeros(shape, np.uint8)
        off = np.array([ox * 16, oy * 16], np.int32)
        p, e = ring - off, ends - off
        lim = np.array([shape[1] * 16, shape[0] * 16])
        near = ((np.maximum(p, e) > -400) & (np.minimum(p, e) < lim + 400)).all(1)
        cv2.polylines(core, [p], True, ink((10, 20, 18), 0.1 * a), size(LINE + 5), cv2.LINE_AA, 4)
        cv2.polylines(core, [p], True, ink(GREEN, 0.55 * a), size(LINE), cv2.LINE_AA, 4)
        for i in np.flatnonzero(near & (bright > 0.01)):
            b = float(bright[i])
            c = BLUE if which[i] else GREEN
            q0, q1 = tuple(map(int, p[i])), tuple(map(int, e[i]))
            cv2.line(glow, q0, q1, ink(c, 0.75 * b * a), size(LINE + BEAM * b + GLOW), cv2.LINE_AA, 4)
            deep = tuple(v * (1 - 0.13 * b * b) for v in c)
            solid = 0.55 + 0.45 * b
            cv2.line(core, q0, q1, ink(deep, solid * a), size(LINE + BEAM * b), cv2.LINE_AA, 4)
        soft = cv2.GaussianBlur(glow, (0, 0), max(0.6, BLUR * s / 1.6))
        inner = np.s_[edge:edge + y1 - y0, edge:edge + x1 - x0]
        rgb[y0:y1, x0:x1] = _over(_over(rgb[y0:y1, x0:x1], np.asarray(soft[inner], np.uint8)), core[inner])


def flying(box: tuple[float, float, float, float], size: tuple[int, int], f: float, area: tuple[int, int],
           s: float) -> tuple[float, float, float, float, float]:
    """长图飞到一半（f 0–1）画在哪：左、上、宽、高，和露出它最下面的多少行。起飞时和框里的最后一屏一样，边飞边往上展开。"""
    (x, y, w, h), (iw, ih), (W, H) = box, size, area
    tw = max(min(w, THUMB * W, LONG_TALL * H * iw / ih), min(w, LONG_WIDE * W))
    th = min(LONG_TALL * H, tw * ih / iw)
    rw, rh = w + (tw - w) * f, h + (th - h) * f
    rows = min(float(ih), rh * iw / rw)
    rh, gap = rows * rw / iw, 24 * s
    return x + (W - gap - rw - x) * f, y + (H - gap - 40 * s - rh - y) * f, rw, rh, rows


_thumb: dict = {"n": None, "img": None, "long": False}  # 截下那一刻的画面：之后画面变了，小图不跟着变


def draw(rgb: np.ndarray, st: dict, s: float, pill: Callable[[str, float, float, float], None]) -> None:
    """照状态画到这一帧（原地改）。pill(字, 中心 x, 中心 y, 不透明度) 画一个标签。"""
    H, W = rgb.shape[:2]
    bx0, by0, bx1, by1 = (v * k for v, k in zip(st["box"], (W, H, W, H), strict=True))
    done = st["shot"]
    if done is not None and _thumb["n"] != st["n"]:
        there = rgb[int(by0):max(int(by0) + 1, int(by1)), int(bx0):max(int(bx0) + 1, int(bx1))]
        _thumb.update(n=st["n"], img=there.copy(), long=False)
        if st.get("pic") and (whole := cv2.imread(st["pic"])) is not None:  # 滚着拼起来的：画整张长图，先缩到框那么宽
            wide = max(2, min(whole.shape[1], round(bx1 - bx0)))
            tall = max(2, round(whole.shape[0] * wide / whole.shape[1]))
            _thumb.update(long=True, img=cv2.cvtColor(cv2.resize(whole, (wide, tall), interpolation=cv2.INTER_AREA),
                                                      cv2.COLOR_BGR2RGB))
    if done is not None and done < FLASH:  # 只闪框里，周围不动
        part = rgb[int(by0):int(by1), int(bx0):int(bx1)]
        if part.size:
            cv2.addWeighted(part, 1 - 0.6 * (1 - done / FLASH), np.full_like(part, 255), 0.6 * (1 - done / FLASH), 0, dst=part)
    half = LINE * s / 2  # 边框的外沿正好是截图的边：框住多少就截下多少，外面的东西（滚动条）一点不压
    x0, y0, x1, y1 = bx0 + half, by0 + half, bx1 - half, by1 - half
    a = _clip(st["t"] / 0.15) * (1 if done is None else 1 - _clip((done - OUT_AT) / OUT))
    if a > 0 and x1 > x0 and y1 > y0:
        inside = (slice(max(0, round(by0)), round(by1)), slice(max(0, round(bx0)), round(bx1)))
        lit = rgb.copy()
        _border(lit, *grown((x0, y0, x1 - x0, y1 - y0), st["t"], W), st["t"], a, s)
        rgb[inside] = lit[inside]  # 光晕也不溢到外面
        if st["screens"]:
            pill(f"已截 {st['screens']:.1f} 屏", (x0 + x1) / 2, y1 - 30 * s, a)
    img: np.ndarray | None = _thumb["img"]
    if done is None or img is None or done < FLY_AT:
        return
    f, a = _smooth((done - FLY_AT) / FLY), 1 - _clip((done - SHOWN) / GONE)
    ih, iw = img.shape[:2]
    gap = 24 * s
    if _thumb["long"]:
        fx, fy, fw, fh, rows = flying((bx0, by0, bx1 - bx0, by1 - by0), (iw, ih), f, (W, H), s)
        px, py, tw, th = round(fx), round(fy), max(2, round(fw)), max(2, round(fh))
        img = img[ih - max(1, round(rows)):]
    else:
        k = min(1.0, THUMB * W / iw, THUMB_TALL * H / ih)
        k = 1 + (k - 1) * f
        tw, th = max(2, round(iw * k)), max(2, round(ih * k))
        px = round(bx0 + (W - gap - tw - bx0) * f)
        py = round(by0 + (H - gap - 40 * s - th - by0) * f)
    small: np.ndarray = cv2.resize(img, (tw, th), interpolation=cv2.INTER_AREA)
    cv2.rectangle(small, (0, 0), (tw - 1, th - 1), (255, 255, 255), max(1, round(3 * s)))
    cx0, cy0, cx1, cy1 = max(0, px), max(0, py), min(W, px + tw), min(H, py + th)
    if a > 0 and cx1 > cx0 and cy1 > cy0:
        rgb[cy0:cy1, cx0:cx1] = cv2.addWeighted(rgb[cy0:cy1, cx0:cx1], 1 - a, small[cy0 - py:cy1 - py, cx0 - px:cx1 - px], a, 0)
    pill("截好了", W - gap - tw / 2, H - gap - 14 * s, _clip((done - SAID_AT) / 0.2) * a)
