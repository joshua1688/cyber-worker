"""录像里的操作效果（cursor overlay）：和直播窗页面（studio/static/assistant.js 的 drawLive）同一套规则、同一组数，
从一个帮手自己的步骤还原它在直播窗里看到的样子，只进这个帮手的录像（几个帮手同时干，各录各的）：

- 光标：「显示操作效果」开着是绿色飞镖，照后台算好的路线游（游时尖朝前、轻轻摆尾，到了冲过一点再弹回，停着轻轻浮，
  刚出现时淡入）；关着是系统箭头，0.22 秒滑过去（先慢后快再慢、带一点弧度）。
- 点击波纹：真按下去的点击才有；白圈、绿圈往外扩、变淡，中心白点上叠小绿点。
- 标签（和窗口里看直播一样；全屏看直播时步骤名在字幕里，录像按窗口里的样子）：底部居中的步骤名，换步骤时淡入、
  停 2 秒淡出；打字时光标右下方「输入 …」，字一个个长出来。
- 声音：点击、按键、滚动各一声，打出来的字一个一声（隔 40 毫秒），一口气按的键一个一声（隔 60 毫秒）。

CursorTrack（工作室进程）每帧给出要画的状态和新出的声音；draw（录像子进程）照状态画，只取光标、波纹、标签那几小块。
页面上的长度单位是「直播窗里的一个点」：录像按直播窗的大小换算（REF_WIDTH 宽的画面里 1 个点 = 1 像素）。
"""
from __future__ import annotations

import math
import random
import threading
import time
from collections.abc import Callable

import numpy as np

REF_WIDTH = 900           # 直播窗里看整块屏大概这么宽：页面上的尺寸按它换算到录像
CLICK_SEC = 0.5           # CLICK_MS
CURSOR_SEC = 0.22         # CURSOR_MS：没有路线时滑过去用多久
TYPE_GAP = 0.04
KEY_GAP = 0.06
LABEL_SEC, LABEL_FADE = 2.0, 0.2
TYPED_SEC, TYPED_FADE, TYPED_MAX = 1.2, 0.3, 16
TIP_REST = -math.pi / 2 - 0.36
DART_COLOR = (47, 201, 142)
CLICK_COLOR = (33, 196, 94)
VOLUME = 1.0              # 和直播时听到的一样响
FONTS = ("/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Light.ttc",
         "/System/Library/Fonts/STHeiti Medium.ttc", "C:/Windows/Fonts/msyh.ttc",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
_RAW = [((55, 30), (0, 0), (-7, -2)), ((43, 41), (-1, -8), (0, 0)), ((64, 98), (0, 0), (3, 8)), ((77, 99), (-4, 7), (0, 0)),
        ((86, 79), (0, 0), (2, -4)), ((95, 70), (-4, 2), (0, 0)), ((108, 63), (0, 0), (7, -4)), ((107, 50), (7, 3), (0, 0))]
ARROW = [(0, 0), (0, 16), (4, 12.5), (7, 19), (9.5, 18), (6.5, 11.5), (11.5, 11.5)]   # 页面自己画的箭头


def _dart_outline(samples: int = 8) -> np.ndarray:
    a = math.radians(20)
    c, s = math.cos(a), math.sin(a)

    def turn(p):
        return (p[0] * c - p[1] * s, p[0] * s + p[1] * c)

    pts = [(turn((v[0] - 55, v[1] - 30)), turn(ti), turn(to)) for v, ti, to in _RAW]
    out = []
    for i, (p0, _, h0) in enumerate(pts):
        p3, h3, _ = pts[(i + 1) % len(pts)]
        p1, p2 = (p0[0] + h0[0], p0[1] + h0[1]), (p3[0] + h3[0], p3[1] + h3[1])
        for k in range(samples):
            t = k / samples
            u = 1 - t
            out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                        u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return np.array(out, np.float32)


DART = _dart_outline()


def _ease(p: float) -> float:
    return 4 * p * p * p if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


def typed_text(t: str) -> str:
    return ("输入  " + (t if len(t) <= TYPED_MAX else "…" + t[1 - TYPED_MAX:])).replace("\n", "⏎")


def _fade(now: float, t: float, rise: float, base: float, end: float, fade: float) -> float:
    return round(max(0.0, min(1.0, (now - t) / rise + base, (end - now) / fade)), 3)


class CursorTrack:
    """steps：取这个帮手当前这件事的步骤（live.Step 列表）。motion / sound：「显示操作效果」「操作音效」开没开。"""

    def __init__(self, steps: Callable[[], list], motion: Callable[[], bool] = lambda: True,
                 sound: Callable[[], bool] = lambda: True, rng: random.Random | None = None):
        self.steps, self.motion, self.sound = steps, motion, sound
        self.rng = rng or random.Random()
        self.cur: dict | None = None        # 和页面 S.cursor 一样：有 keys 是照路线游，没有是滑过去
        self.ripples: list[tuple[float, float, float]] = []
        self.label: dict | None = None      # 底部步骤名 {text, t}
        self.typed: dict | None = None      # 打字标签 {text, t, last, step}
        self._seen: list[tuple[int, bool, int, int]] = []
        self._primed = False  # 第一次只记下已有的步骤：录像中途开始（新的一局）时，之前那些不当成刚发生的再响一遍

    # ---------- 跟着步骤走（页面 onState） ----------

    def tick(self, now: float) -> tuple[dict | None, list[tuple[float, np.ndarray]]]:
        """这一刻要画什么（None = 什么都不画）和新出的声音 [(时刻, int16 立体声 48 kHz)]。"""
        try:
            steps = list(self.steps() or [])
        except Exception:  # noqa: BLE001 —— 取不到步骤（这件事刚结束）：这一帧照旧
            steps = []
        sounds: list[tuple[float, np.ndarray]] = []
        last = steps[-1] if steps else None
        if last is not None and last.at:
            if last.glide:
                self._glide(last.glide, (len(steps), tuple(last.glide[0]), tuple(last.glide[-1])), now)
            else:
                self._move(float(last.at[0]), float(last.at[1]), now)
        for i, st in enumerate(steps if self._primed else []):
            old = self._seen[i] if i < len(self._seen) and self._seen[i][0] == id(st) else (id(st), False, 0, 0)
            if st.hit and not old[1]:
                if st.at and st.action == "click":
                    self.ripples.append((st.at[0], st.at[1], now))
                if not st.keys:
                    kind = "scroll" if st.action == "scroll" else "key" if st.action == "key" else "click"
                    sounds += self._sound(kind, now, label=st.name.removeprefix("按 "), dy=5)
            if len(st.typed) > old[2]:
                for n, ch in enumerate(st.typed[old[2]:]):
                    sounds += self._sound("type", now + n * TYPE_GAP, text=ch)
                keep = self.typed is not None and self.typed["step"] == i
                self.typed = {"text": st.typed, "t": self.typed["t"] if keep else now, "last": now, "step": i}
            for n, k in enumerate(st.keys[old[3]:]):
                sounds += self._sound("key", now + n * KEY_GAP, label=k)
        if last is not None and (self.label is None or last.name != self.label["text"]):
            self.label = {"text": last.name, "t": now}
        self._seen = [(id(st), bool(st.hit), len(st.typed), len(st.keys)) for st in steps]
        self._primed = True
        return self._state(now), sounds

    def _glide(self, keys, key, now: float) -> None:
        c = self.cur
        if c is not None and c.get("key") == key:
            return
        self.cur = {"keys": [(float(x), float(y), float(t)) for x, y, t in keys], "key": key, "t": now,
                    "born": c["born"] if c else now, "dir": c.get("dir") if c else None, "last": None}

    def _move(self, x: float, y: float, now: float) -> None:
        c = self.cur
        if c is not None and "keys" not in c and (c["x"], c["y"]) == (x, y):
            return
        f = self._pos(now) if c else {"x": x - 0.04, "y": y + 0.05}
        self.cur = {"x": x, "y": y, "fx": f["x"], "fy": f["y"], "t": now, "born": c["born"] if c else now}

    def _pos(self, now: float) -> dict:
        """页面 cursorNow：照路线插值（still = 到了以后又过了几秒，没到是 -1）；没有路线就缓动加一点弧度滑过去。"""
        c = self.cur
        if "keys" in c:
            ks, el = c["keys"], now - c["t"]
            end = ks[-1][2]
            if el >= end:
                return {"x": ks[-1][0], "y": ks[-1][1], "still": el - end}
            k = 1
            while k < len(ks) - 1 and ks[k][2] < el:
                k += 1
            (x0, y0, t0), (x1, y1, t1) = ks[k - 1], ks[k]
            r = (el - t0) / ((t1 - t0) or 1)
            return {"x": x0 + (x1 - x0) * r, "y": y0 + (y1 - y0) * r, "still": -1}
        p = min(1.0, (now - c["t"]) / CURSOR_SEC)
        e = _ease(p)
        bend = math.sin(math.pi * e) * 0.12
        dx, dy = c["x"] - c["fx"], c["y"] - c["fy"]
        return {"x": c["fx"] + dx * e - dy * bend, "y": c["fy"] + dy * e + dx * bend, "still": -1}

    # ---------- 这一帧画什么（页面 drawLive） ----------

    def _state(self, now: float) -> dict | None:
        self.ripples = [r for r in self.ripples if now - r[2] < CLICK_SEC]
        out: dict = {"ripples": [[round(x, 5), round(y, 5), round((now - t) / CLICK_SEC, 3)] for x, y, t in self.ripples]}
        pos = None
        if self.cur is not None:
            pos = self._pos(now)
            alpha = round(min(1.0, (now - self.cur["born"]) / 0.2), 3)
            if "keys" in self.cur and self.motion():
                out["dart"] = self._dart(pos, now, alpha)
            elif "keys" not in self.cur:
                out["arrow"] = {"x": round(pos["x"], 5), "y": round(pos["y"], 5), "a": alpha}
        typing = self.typed is not None and now - self.typed["last"] < TYPED_SEC + TYPED_FADE
        if self.label is not None and now - self.label["t"] < LABEL_SEC + LABEL_FADE and not typing:
            t = self.label["t"]
            out["label"] = {"text": self.label["text"], "a": _fade(now, t, 0.18, 0.0, t + LABEL_SEC + LABEL_FADE, LABEL_FADE)}
        if typing:
            ty = self.typed
            out["typed"] = {"text": typed_text(ty["text"]), "x": round(pos["x"], 5) if pos else None,
                            "y": round(pos["y"], 5) if pos else None,
                            "a": _fade(now, ty["t"], 0.1, 0.2, ty["last"] + TYPED_SEC + TYPED_FADE, TYPED_FADE)}
        if not out["ripples"] and not any(k in out for k in ("dart", "arrow", "label", "typed")):
            return None
        return out

    def _dart(self, pos: dict, now: float, alpha: float) -> dict:
        """飞镖：朝向跟着这一帧挪的方向；游时摆尾；到了冲过一点再弹回；停着轻轻浮（偏移按直播窗的点算）。"""
        c = self.cur
        px, py = pos["x"] * REF_WIDTH, pos["y"] * REF_WIDTH   # 只用来算方向和快慢
        sp = math.hypot(px - c["last"][0], py - c["last"][1]) if c["last"] else 0.0
        if pos["still"] < 0 and sp > 0.3:
            c["dir"] = math.atan2(py - c["last"][1], px - c["last"][0])
        c["last"] = (px, py)
        w = min(1.0, sp / 6)
        d = c["dir"] if c["dir"] is not None else TIP_REST
        ox = oy = tilt = 0.0
        still = pos["still"]
        if 0 <= still < 0.4:
            o = 6 * math.exp(-still / 0.1) * math.sin(still * math.pi * 2 / 0.26)
            ox, oy = math.cos(d) * o, math.sin(d) * o
        if still > 0.3:
            fa, ang = min(1.0, (still - 0.3) / 0.6), (still - 0.3) / 4 * math.pi * 2
            ox, oy, tilt = math.sin(ang) * 2 * fa, -math.sin(ang * 2) * 1.5 * fa, math.sin(ang) * 0.03 * fa
        rot = d - TIP_REST + math.sin(now * 8) * 0.07 * w + tilt
        return {"x": round(pos["x"], 5), "y": round(pos["y"], 5), "ox": round(ox, 2), "oy": round(oy, 2),
                "rot": round(rot, 4), "a": alpha}

    def _sound(self, kind: str, at: float, **kw) -> list[tuple[float, np.ndarray]]:
        if not self.sound():
            return []
        from cyber_worker.flow.io import sounds

        from .audio import resample
        return [(at + delay, resample(sounds.pick(name, self.rng) * VOLUME, sounds.RATE))
                for name, delay in sounds.cues(kind, kw)]


# ---------- 录像子进程：照状态画 ----------

_FONT: dict = {}


def _font(size: int):
    from PIL import ImageFont
    if size not in _FONT:
        _FONT[size] = None
        for path in FONTS:
            try:
                _FONT[size] = ImageFont.truetype(path, size)
                break
            except OSError:
                continue
        if _FONT[size] is None:
            _FONT[size] = ImageFont.load_default()
    return _FONT[size]


def draw(rgb: np.ndarray, state: dict | None) -> np.ndarray:
    """照 CursorTrack 的状态画到这一帧（RGB，原地改并返回）。只处理要画的那几小块，不整帧转换。"""
    if not state:
        return rgb
    h, w = rgb.shape[:2]
    s = w / REF_WIDTH
    for x, y, t in state.get("ripples") or []:
        cx, cy = x * w, y * h
        _patch(rgb, cx, cy, 60 * s, lambda put, ox, oy, cx=cx, cy=cy, t=t: _ripple(put, cx - ox, cy - oy, t, s))
    if d := state.get("dart"):
        cx, cy = d["x"] * w + d["ox"] * s, d["y"] * h + d["oy"] * s
        _patch(rgb, cx, cy, 50 * s, lambda put, ox, oy: _dart(put, cx - ox, cy - oy, d["rot"], s, d["a"]))
    if a := state.get("arrow"):
        ax, ay = a["x"] * w, a["y"] * h
        _patch(rgb, ax + 10 * s, ay + 12 * s, 30 * s, lambda put, ox, oy: _arrow(put, ax - ox, ay - oy, s, a["a"]))
    if lb := state.get("label"):
        _pill(rgb, lb["text"], w / 2, h - 24 * s, lb["a"], s)
    if ty := state.get("typed"):
        half = (_font(max(8, round(13 * s))).getlength(ty["text"]) + 24 * s) / 2
        gap = 6 * s
        tx = min(max(ty["x"] * w + 20 * s + half, half + gap), w - half - gap) if ty.get("x") is not None else w / 2
        tyy = min(ty["y"] * h + 44 * s, h - 19 * s) if ty.get("y") is not None else h - 24 * s
        _pill(rgb, ty["text"], tx, tyy, ty["a"], s)
    return rgb


def _patch(rgb: np.ndarray, cx: float, cy: float, pad: float, paint) -> None:
    """取 (cx, cy) 周围一块，按顺序一层层半透明叠上去（和 canvas 一样），再放回去。"""
    from PIL import Image, ImageDraw, ImageFilter
    h, w = rgb.shape[:2]
    x0, y0 = max(0, int(cx - pad)), max(0, int(cy - pad))
    x1, y1 = min(w, int(cx + pad)), min(h, int(cy + pad))
    if x1 <= x0 or y1 <= y0:
        return
    holder = {"img": Image.fromarray(rgb[y0:y1, x0:x1]).convert("RGBA")}

    def put(fn, blur: float = 0.0) -> None:
        layer = Image.new("RGBA", holder["img"].size, (0, 0, 0, 0))
        fn(ImageDraw.Draw(layer))
        if blur:
            layer = layer.filter(ImageFilter.GaussianBlur(blur))
        holder["img"] = Image.alpha_composite(holder["img"], layer)

    paint(put, x0, y0)
    rgb[y0:y1, x0:x1] = np.asarray(holder["img"].convert("RGB"))


def _ring(x, y, r, width, color):  # 线宽以半径为中心往两边长（canvas 的 stroke）
    return lambda g: g.ellipse((x - r - width / 2, y - r - width / 2, x + r + width / 2, y + r + width / 2),
                               outline=color, width=max(1, round(width)))


def _dot(x, y, r, color):
    return lambda g: g.ellipse((x - r, y - r, x + r, y + r), fill=color)


def _ripple(put, x: float, y: float, t: float, s: float) -> None:
    e = 1 - (1 - t) ** 3
    r = (8 + 24 * e) * s
    put(_ring(x, y, r, 5 * s, (255, 255, 255, int(255 * (1 - t) * 0.85))))
    put(_ring(x, y, r, 3 * s, (*CLICK_COLOR, int(255 * (1 - t)))))
    d = max(0.0, 1 - 2 * t)
    if d:
        put(_dot(x, y, 6 * s, (255, 255, 255, int(255 * d * 0.85))))
        put(_dot(x, y, 4.5 * s, (*CLICK_COLOR, int(255 * d))))


def _dart(put, x: float, y: float, rot: float, s: float, alpha: float) -> None:
    k = 0.27 * s
    c, sn = math.cos(rot), math.sin(rot)
    pts = [(x + (px * c - py * sn) * k, y + (px * sn + py * c) * k) for px, py in DART]
    a = int(255 * alpha)
    put(lambda g: g.polygon(pts, fill=(*DART_COLOR, int(a * 0.7))), blur=max(1.0, 26 * k / 2))   # 绿色光晕
    put(lambda g: g.polygon(pts, fill=(*DART_COLOR, a), outline=(255, 255, 255, a), width=max(1, round(5 * k))))


def _arrow(put, x: float, y: float, s: float, alpha: float) -> None:
    pts = [(x + px * s, y + py * s) for px, py in ARROW]
    a = int(255 * alpha)
    put(lambda g: g.polygon(pts, fill=(0, 0, 0, a), outline=(255, 255, 255, a), width=max(1, round(s))))


def _pill(rgb: np.ndarray, text: str, cx: float, cy: float, alpha: float, s: float) -> None:
    """页面的标签：深色半透明圆角条、细白边、白字。"""
    if alpha <= 0:
        return
    font = _font(max(8, round(13 * s)))
    tw = font.getlength(text) + 24 * s
    hh = 13 * s

    def paint(put, ox, oy):
        box = (cx - tw / 2 - ox, cy - hh - oy, cx + tw / 2 - ox, cy + hh - oy)
        put(lambda g: g.rounded_rectangle(box, radius=hh, fill=(24, 24, 27, int(255 * 0.88 * alpha)),
                                          outline=(255, 255, 255, int(255 * 0.24 * alpha)), width=max(1, round(s))))
        put(lambda g: g.text((cx - ox, cy - oy), text, font=font, fill=(255, 255, 255, int(255 * alpha)), anchor="mm"))

    _patch(rgb, cx, cy, max(tw / 2, hh) + 4 * s, paint)


class FocusSounds:
    """直播的操作音效（和录像同一套合成）：每个帮手一条 CursorTrack，各自记着响过哪些步骤；
    只把正在直播的那个帮手的声音交给 push(时刻, PCM)。别的帮手也跟着走（不出声），换过去时不会把旧步骤补响一遍。
    workers() → (正看着的帮手, {帮手: 步骤})；sound() → 「操作音效」开没开。"""

    def __init__(self, workers: Callable[[], tuple[str, dict[str, list]]], sound: Callable[[], bool],
                 push: Callable[[float, np.ndarray], None], fps: float = 20.0):
        self.workers, self.sound, self.push, self.gap = workers, sound, push, 1 / fps
        self._tracks: dict[str, CursorTrack] = {}
        self._steps: dict[str, list] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="stream-sounds")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def tick(self, now: float) -> None:
        focus, self._steps = self.workers()
        for wid in list(self._tracks):
            if wid not in self._steps:
                del self._tracks[wid]
        for wid in self._steps:
            track = self._tracks.get(wid)
            if track is None:
                track = self._tracks[wid] = CursorTrack(lambda w=wid: self._steps.get(w, []), lambda: False, self.sound)
            _, sounds = track.tick(now)
            if wid == focus:
                for at, pcm in sounds:
                    self.push(at, pcm)

    def _run(self) -> None:
        while not self._stop.wait(self.gap):
            try:
                self.tick(time.monotonic())
            except Exception:  # noqa: BLE001, S112 —— 音效合成出错不能断了推流
                continue
