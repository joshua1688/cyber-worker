"""录像里的触点（手机、平板上的手指）：和直播窗页面 assistant/touch-points.js 同一套规则、同一组数。

按着是实心绿点带光，划过拖一条越来越细、越来越淡的尾巴，长按绕一圈进度，两根手指之间连虚线；没按着是淡淡的绿点。
TouchPoints（工作室进程）算每帧的状态，draw（录像子进程）照着画。位置是画面的 0–1，大小按 1920 宽的画面算。
"""
from __future__ import annotations

import math
from collections.abc import Callable
from itertools import pairwise

import numpy as np

COLOR = (47, 201, 142)
TRAIL_SEC = 0.4      # 尾巴是最近多久划过的
TRAIL_BACK = 0.18    # 抬起后尾巴收回触点里多久；收完触点才变淡，两样不同时半透明
LIFT_SEC = 0.18      # 触点从按着的样子变成淡点多久
TAIL_WIDTH, TAIL_FULL = 15, 70  # 尾巴在触点那头的半宽；短于这么长的按比例细一点
TAIL_SMOOTH = 6      # 拐弯处磨圆：每个点和前后两点取平均，来这么多遍
TAIL_ALPHA = ((0.0, 0.55, 1.0), (0.0, 0.2, 0.62))  # 从尾巴尖到触点的浓淡
HIT_SEC = 0.8        # 按下那一圈扩散多久
HOLD_FROM = 0.4      # 停着不动这么久才算长按，画进度
HOLD_FULL = 1.0      # 进度最多这么久转满
SLOP = 0.006         # 画面的比例：挪开这么多才算动了
LIVE_MAX = 60.0      # 一步一步按着的：这么久没等到抬起就不画了
TRAIL_POINTS = 20
MORPH_RATE = 20.0    # 光标 ↔ 触点变形的快慢（临界阻尼弹簧的角频率）：约 0.25 秒到位，不回弹
MORPH_DONE = 0.004   # 差这么点就算变完了
EDGE_SLACK = 0.005   # 出了画面边这么远才变回光标：贴着边走不来回变
SPREAD_SEC = 0.15    # 多指手势：其余手指从第一根分出来多久
MERGE_SEC = 0.3      # 抬起后并回第一根多久
IDLE_RADIUS, IDLE_ALPHA = 20, 0.45
HIDE_AFTER = 2.0     # 没操作这么久，淡点就自己隐去，不挡画面
HIDE_SEC, SHOW_SEC = 0.6, 0.15  # 隐去、再出现各多久
DOWN_RADIUS = 16


def _ease(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3 - 2 * u)


def _contains(area, p, slack: float = 0.0) -> bool:
    x, y, w, h = area
    return x - slack <= p[0] <= x + w + slack and y - slack <= p[1] <= y + h + slack


class Morph:
    """光标的形态：0 是绿色光标，1 是手指的触点。进了触屏画面变触点，出来变回光标。"""

    def __init__(self) -> None:
        self.at = 0.0
        self._speed = 0.0
        self._inside = False
        self._area: tuple | None = None  # 触屏的画面在哪
        self._leaving = False            # 正要去画面外面：游到边上才变回光标
        self._last: float | None = None

    def aim(self, area, at: tuple[float, float] | None) -> None:
        """这一步要去的地方。area：触屏的画面（这一步操作触屏），None 是别的窗口。"""
        if area is not None:
            self._area, self._leaving = tuple(area), False
        elif self._area is not None:
            self._leaving = True
            if at is not None and _contains(self._area, at):  # 换成了同一处的电脑窗口：没有边可过，马上变
                self._area = None

    def tick(self, now: float, pos: tuple[float, float], down: bool) -> float:
        self._inside = down or (self._area is not None  # 手指按着时一定在画面里
                                and _contains(self._area, pos, EDGE_SLACK if self._inside else 0.0))
        if self._leaving and not self._inside:
            self._area = None
        if self._last is None or down:  # 刚出现就在画面里、已经按下去了：不演变形
            self.at, self._speed = float(self._inside), 0.0
        else:  # 起步和收尾都慢慢来；中途掉头接着现在的快慢走
            goal, dt = float(self._inside), now - self._last
            off, fade = self.at - goal, math.exp(-MORPH_RATE * dt)
            push = (self._speed + MORPH_RATE * off) * dt
            self.at, self._speed = goal + (off + push) * fade, (self._speed - MORPH_RATE * push) * fade
            if abs(self.at - goal) < MORPH_DONE:
                self.at, self._speed = goal, 0.0
        self._last = now
        return min(1.0, max(0.0, self.at))


class AutoHide:
    """淡点的自动隐藏（auto-hide）：停下 HIDE_AFTER 后淡出，一有动作马上回来。"""

    def __init__(self) -> None:
        self._shown = 1.0
        self._busy: float | None = None  # 最近一次有动作的时刻
        self._last = 0.0

    def tick(self, now: float, busy: bool) -> float:
        if busy or self._busy is None:
            self._busy = now
        dt, self._last = max(0.0, now - self._last), now
        step = -dt / HIDE_SEC if now - self._busy > HIDE_AFTER else dt / SHOW_SEC
        self._shown = min(1.0, max(0.0, self._shown + step))
        return _ease(self._shown)


def place(path: list, el: float) -> tuple[float, float]:
    """这一刻手指在哪：轨迹上按时间插值。"""
    if el <= path[0][2]:
        return path[0][0], path[0][1]
    for (x0, y0, t0), (x1, y1, t1) in pairwise(path):
        if el < t1:
            r = (el - t0) / ((t1 - t0) or 1)
            return x0 + (x1 - x0) * r, y0 + (y1 - y0) * r
    return path[-1][0], path[-1][1]


def rest(path: list) -> float:
    """按下后停在原地多久才开始挪（一直没挪就是整个时长）。"""
    for x, y, _ in path:
        if math.hypot(x - path[0][0], y - path[0][1]) > SLOP:
            break
    else:
        return path[-1][2] - path[0][2]
    still = [t for x, y, t in path if math.hypot(x - path[0][0], y - path[0][1]) <= SLOP]
    return still[-1] - path[0][2]


def strokes(paths: list[list]) -> list[list]:
    """一次操作里的触点按时间分组：同时按着的是几根手指（一组），抬起后再按下的是同一根手指的下一下（另一组）。"""
    groups: list[list] = []
    end = 0.0
    for path in sorted(paths, key=lambda c: c[0][2]):
        if groups and path[0][2] < end:
            groups[-1].append(path)
        else:
            groups.append([path])
        end = max(end, path[-1][2])
    return groups


class TouchPoints:
    def __init__(self) -> None:
        # {t 开始的时刻, contacts 每根手指的轨迹, live 还按着（一步一步来的）, until 这次操作整个做完的时刻}
        self.gestures: list[dict] = []

    def add(self, o: dict, now: float) -> tuple[float, float] | None:
        """一个触屏操作。返回手指抬起后停在哪，没有就 None。"""
        kind, live = o.get("kind"), next((g for g in self.gestures if g["live"]), None)
        if kind == "touch":
            paths = [[tuple(p) for p in c] for c in o.get("contacts") or [] if c]
            if not paths:
                return None
            until, last = now + max(c[-1][2] for c in paths), paths[0]
            for group in strokes(paths):
                t0, last = group[0][0][2], group[0]
                self.gestures.append({"t": now + t0, "live": False, "until": until,
                                      "contacts": [[(x, y, t - t0) for x, y, t in c] for c in group]})
            return last[-1][0], last[-1][1]
        if kind == "press" and "x" in o:
            if live:
                live["live"] = False
            self.gestures.append({"t": now, "contacts": [[(o["x"], o["y"], 0.0)]], "live": True, "until": now})
            return o["x"], o["y"]
        if kind == "release" and live:
            x, y = (o["x"], o["y"]) if "x" in o else live["contacts"][0][-1][:2]
            live["contacts"][0].append((x, y, now - live["t"]))
            live["live"] = False
            return x, y
        return None

    def down(self, now: float) -> bool:
        """这一刻有没有手指按着。"""
        return any(g["live"] or now - g["t"] <= max(c[-1][2] for c in g["contacts"]) for g in self.gestures)

    def move(self, x: float, y: float, now: float) -> None:
        for g in self.gestures:
            if g["live"]:
                g["contacts"][0].append((x, y, now - g["t"]))

    def state(self, now: float, idle: tuple[float, float, float] | None) -> dict | None:
        """idle：没按着时淡点的位置和不透明度（x, y, a）。"""
        self.gestures = [g for g in self.gestures if (now - g["t"] < LIVE_MAX if g["live"] else now < max(
            g["until"], g["t"] + max(c[-1][2] for c in g["contacts"])) + HIT_SEC)]
        begun = [g for g in self.gestures if g["t"] <= now]
        if idle is not None and begun:  # 连着划几下：淡点停在刚划完的那一下抬手的地方
            idle = (*place(begun[-1]["contacts"][0], now - begun[-1]["t"]), idle[2])
        fingers, links, lifted = [], [], []
        for g in self.gestures:
            el, down = now - g["t"], []
            first, count = g["contacts"][0], len(g["contacts"])
            for n, path in enumerate(g["contacts"]):
                if g["live"]:
                    path = [*path, (*path[-1][:2], max(el, path[-1][2]))]
                t0, t1 = path[0][2], path[-1][2]
                if el < t0 or el > t1 + HIT_SEC:
                    continue
                on = g["live"] or el <= t1
                if not on and g is not begun[-1]:  # 又按下去了：同一根手指，上一下的触点和尾巴不留
                    continue
                x, y = place(path, el)
                if n and el - t0 < SPREAD_SEC:  # 从第一根手指分出来
                    k, (fx, fy) = 1 - (1 - (el - t0) / SPREAD_SEC) ** 2, place(first, el)
                    x, y = fx + (x - fx) * k, fy + (y - fy) * k
                still = rest(path)
                moved = any(math.hypot(p[0] - path[0][0], p[1] - path[0][1]) > SLOP for p in path)
                back = TRAIL_BACK if moved else 0.0
                solid = 1.0 if on else 1 - _ease((el - t1 - back) / LIFT_SEC)
                if not on and not n and solid:
                    lifted.append((x, y, solid, moved))
                merge = max(0.0, (el - t1 - back) / MERGE_SEC) if n and count > 1 and not on else None
                if merge is not None and merge < 1:  # 尾巴收完后并回第一根
                    fx, fy = place(first, el)
                    k = merge * merge
                    fingers.append({"x": round(x + (fx - x) * k, 5), "y": round(y + (fy - y) * k, 5), "on": False,
                                    "a": round(1 - merge, 3), "solid": round(solid, 3), "idle": True,
                                    "hold": 0.0, "hit": None, "trail": []})
                since = el - TRAIL_SEC if on else t1 - TRAIL_SEC * (1 - _ease((el - t1) / TRAIL_BACK))
                since = max(t0, since)
                trail = [] if not moved or since >= t1 or (n and el - t0 < SPREAD_SEC) else [
                    place(path, since + (min(el, t1) - since) * i / TRAIL_POINTS) for i in range(TRAIL_POINTS + 1)]
                full = HOLD_FULL if g["live"] else min(HOLD_FULL, still)
                fingers.append({
                    "x": round(x, 5), "y": round(y, 5), "on": on, "a": 1.0, "solid": round(solid, 3),
                    "hold": round(min(1.0, (el - t0) / full if not g["live"] else still / full), 3)
                    if on and still >= HOLD_FROM else 0.0,
                    "hit": round((el - t0) / HIT_SEC, 3) if (not moved or still >= HOLD_FROM) and el - t0 < HIT_SEC else None,
                    "trail": [[round(a, 5), round(b, 5)] for a, b in trail]})
                if on:
                    down.append([round(x, 5), round(y, 5)])
            if len(down) == 2:
                links.append(down)
        if idle is None or any(f["on"] for f in fingers):  # 紧接着划下一下：上一下的触点边变淡边消失
            fingers += [{"x": round(x, 5), "y": round(y, 5), "on": False, "a": round(solid, 3), "solid": round(solid, 3),
                         "idle": True, "hold": 0.0, "hit": None, "trail": []} for x, y, solid, moved in lifted if moved]
        else:
            fingers.append({"x": round(idle[0], 5), "y": round(idle[1], 5), "on": False, "a": idle[2], "idle": True,
                            "solid": round(max((p[2] for p in lifted), default=0.0), 3),
                            "hold": 0.0, "hit": None, "trail": []})
        return {"fingers": fingers, "links": links} if fingers else None


def _tail(points: list, size: tuple[int, int], s: float, hole: float):
    """尾巴的浓淡图：一整条，从触点往后越来越细、越来越淡；触点里面（半径 hole）不画，变淡时透不出来。"""
    from PIL import Image, ImageDraw
    path = [points[0]]
    for p in points[1:]:
        if math.dist(p, path[-1]) > 0.5:
            path.append(p)
    for _ in range(TAIL_SMOOTH):
        path = [path[0], *(((a[0] + 2 * b[0] + c[0]) / 4, (a[1] + 2 * b[1] + c[1]) / 4)
                           for a, b, c in zip(path, path[1:], path[2:], strict=False)), *path[1:][-1:]]
    far = [0.0]
    for p, q in pairwise(path):
        far.append(far[-1] + math.dist(p, q))
    if far[-1] < 6 * s:
        return None
    width, left, right = TAIL_WIDTH * s * min(1.0, far[-1] / (TAIL_FULL * s)), [], []
    for i, (x, y) in enumerate(path):
        (ax, ay), (bx, by) = path[max(0, i - 1)], path[min(len(path) - 1, i + 1)]
        d, r = math.hypot(bx - ax, by - ay) or 1, width * (far[i] / far[-1]) ** 0.85
        nx, ny = -(by - ay) / d * r, (bx - ax) / d * r
        left.append((x + nx, y + ny))
        right.append((x - nx, y - ny))
    big = Image.new("L", (size[0] * 2, size[1] * 2))  # 放大画再缩小：边不起锯齿
    ImageDraw.Draw(big).polygon([(x * 2, y * 2) for x, y in [*left, *right[::-1]]], fill=255)
    (x0, y0), (x1, y1) = path[0], points[-1]
    ys, xs = np.mgrid[0:size[1], 0:size[0]]
    along = ((xs - x0) * (x1 - x0) + (ys - y0) * (y1 - y0)) / ((x1 - x0) ** 2 + (y1 - y0) ** 2 or 1)
    alpha = np.interp(along, *TAIL_ALPHA) * np.clip(np.hypot(xs - x1, ys - y1) - hole + 0.5, 0, 1)
    return Image.fromarray((np.asarray(big.resize(size, Image.Resampling.BOX)) * alpha).astype(np.uint8))


def draw(patch: Callable, state: dict, w: int, h: int, s: float) -> None:
    """patch(cx, cy, pad, paint)：取那一块来画（cursor._patch）。"""
    def ring(x, y, r, width, color):
        return lambda g: g.ellipse((x - r - width / 2, y - r - width / 2, x + r + width / 2, y + r + width / 2),
                                   outline=color, width=max(1, round(width)))

    def over(points, pad, paint):
        xs, ys = [p[0] * w for p in points], [p[1] * h for p in points]
        patch((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2,
              max(max(xs) - min(xs), max(ys) - min(ys)) / 2 + pad * s, paint)

    def link(put, ox, oy, ends):
        (x0, y0), (x1, y1) = [(x * w - ox, y * h - oy) for x, y in ends]
        far = math.hypot(x1 - x0, y1 - y0) or 1
        for i in range(int(far / (13 * s)) + 1):
            a, b = i * 13 * s / far, min(1.0, (i * 13 + 4) * s / far)
            if a < 1:
                put(lambda g, a=a, b=b: g.line((x0 + (x1 - x0) * a, y0 + (y1 - y0) * a, x0 + (x1 - x0) * b, y0 + (y1 - y0) * b),
                                               fill=(*COLOR, 140), width=max(1, round(3 * s))))

    def finger(put, ox, oy, f):
        x, y = f["x"] * w - ox, f["y"] * h - oy
        pts = [(a * w - ox, b * h - oy) for a, b in f["trail"]]
        solid = f["solid"]
        r = (IDLE_RADIUS + (DOWN_RADIUS - IDLE_RADIUS) * solid) * s
        if pts:
            def tail(g):
                if mask := _tail(pts, g.im.size, s, r):
                    g.bitmap((0, 0), mask, fill=(*COLOR, 255))
            put(tail, glow=COLOR)
        if f["hit"] is not None:
            put(ring(x, y, (18 + 26 * f["hit"]) * s, 4 * s, (*COLOR, int(255 * (1 - f["hit"])))))
        if f["on"] or f.get("idle"):
            a, dot = f["a"], (x - r, y - r, x + r, y + r)
            if solid:
                put(lambda g: g.ellipse(dot, fill=(*COLOR, int(200 * a * solid))), blur=max(1.0, 9 * s), glow=COLOR)
            put(lambda g: g.ellipse(dot, fill=(*COLOR, int(255 * a * (IDLE_ALPHA + (1 - IDLE_ALPHA) * solid)))))
            put(ring(x, y, r, 3 * s, (255, 255, 255, int(255 * a))))
        if f["hold"]:
            r = 31 * s
            put(ring(x, y, r, 5 * s, (0, 0, 0, 102)))
            box = (x - r - 2.5 * s, y - r - 2.5 * s, x + r + 2.5 * s, y + r + 2.5 * s)
            put(lambda g: g.arc(box, -90, -90 + 360 * f["hold"], fill=(*COLOR, 255), width=max(1, round(5 * s))))

    for ends in state["links"]:
        over(ends, 6, lambda put, ox, oy, e=ends: link(put, ox, oy, e))
    for f in state["fingers"]:
        over([(f["x"], f["y"]), *f["trail"]], 60, lambda put, ox, oy, f=f: finger(put, ox, oy, f))
