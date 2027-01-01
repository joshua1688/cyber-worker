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
from pathlib import Path

import numpy as np

from cyber_worker.automation.io import sounds

from . import shot_frame, touch_points

REF_WIDTH = 900           # 直播窗里看整块屏大概这么宽：拖动、转向这些判断按它换算
DRAW_WIDTH = 1920         # 录像的场景页（1920 宽、一个点一个像素）画光标和特效的大小：这里照它画，接手前后一样大
CLICK_SEC = 0.5           # CLICK_MS
CURSOR_SEC = 0.22         # CURSOR_MS：没有路线时滑过去用多久
HAND_SEC = 0.06           # HAND_MS：按着挪时光标从上一个位置走到新位置用多久
TURN_MIN = 5.0            # TURN_MIN：光标挪了这么多（直播窗的点）才转朝向
TYPE_GAP = 0.04
AHEAD = 6.0  # 操作的时刻最多可以排到几秒之后（你一次报来好几个字，照人打字的速度排开）
YOU_GAIN = 0.5  # 你打字的声音比帮手的轻一半：是旁边的人在打，不抢帮手操作的声音
KEY_GAP = 0.06
TYPED_SEC, TYPED_FADE, TYPED_MAX = 1.2, 0.3, 16
TIP_REST = -math.pi / 2 - 0.36
DART_COLOR = (47, 201, 142)
CLICK_COLOR = (33, 196, 94)
# 和页面 assistant.js 的 opFx 一样（照执行时屏幕上的 effects.EffectBoard）：左键绿、右键橙、中键蓝
BUTTON_COLOR = {"left": CLICK_COLOR, "right": (245, 158, 10), "middle": (56, 189, 247)}
BUTTON_TEXT = {"right": "右键", "middle": "中键"}
HOVER_COLOR = BUTTON_COLOR["middle"]
DOUBLE_SEC, PRESS_FADE, HOVER_SEC, KBD_SEC, WHEEL_SEC, TAG_FADE = 0.6, 0.6, 1.0, 1.2, 0.8, 0.3
DRAG_SLOP = 8 / REF_WIDTH  # 按住挪开这么远（画面宽的比例）算拖动，不然是长按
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


def _dot_outline(shape: np.ndarray) -> np.ndarray:
    """和飞镖轮廓一一对应的圆（半径 1）：尖对着圆的最前面，按走过的轮廓长度均匀铺开，中间每一步都不打结。"""
    nxt = np.roll(shape, -1, axis=0)
    step = np.linalg.norm(nxt - shape, axis=1)
    along = np.concatenate([[0.0], np.cumsum(step)[:-1]]) / step.sum()
    way = np.sign(np.sum(shape[:, 0] * nxt[:, 1] - nxt[:, 0] * shape[:, 1]))
    a = TIP_REST + way * along * 2 * math.pi
    return np.stack([np.cos(a), np.sin(a)], axis=1)


DOT = _dot_outline(DART)


def _ease(p: float) -> float:
    return 4 * p * p * p if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


_KEY_NAMES = {"cmd": "⌘", "command": "⌘", "ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "option": "⌥", "shift": "Shift",
              "enter": "Enter", "return": "Enter", "esc": "Esc", "escape": "Esc", "space": "空格", "tab": "Tab",
              "backspace": "Backspace", "delete": "Delete"}


def key_name(k: str) -> str:
    """按键照执行时的写法（页面 keyName）：ctrl+v → Ctrl + V。"""
    return " + ".join(p.upper() if len(p) == 1 else _KEY_NAMES.get(p.lower(), p) for p in k.split("+"))


def by_caret(caret, touch, half: float, w: float, h: float, s: float) -> tuple[float, float]:
    """打字标签的中心：紧挨在输入光标下面，下面放不下放上面；放得下就不出设备的画面。和页面的 byCaret 一样。"""
    x, top, bottom = caret
    gap = 6 * s
    left, right = (touch[0] * w, (touch[0] + touch[2]) * w) if touch else (0.0, w)
    if right - left < 2 * (half + gap):
        left, right = 0.0, w
    cx = min(max(x * w - 12 * s + half, left + half + gap), right - half - gap)
    cy = bottom * h + 19 * s
    return cx, cy if cy + 13 * s <= h else top * h - 19 * s


def typed_text(t: str) -> str:
    return ("输入  " + (t if len(t) <= TYPED_MAX else "..." + t[1 - TYPED_MAX:])).replace("\n", "⏎")


def _fade(now: float, t: float, rise: float, base: float, end: float, fade: float) -> float:
    return round(max(0.0, min(1.0, (now - t) / rise + base, (end - now) / fade)), 3)


class CursorTrack:
    """steps：取这个帮手当前这件事的步骤（live.Step 列表）。motion / sound：「显示操作效果」「操作音效」开没开。"""

    def __init__(self, steps: Callable[[], list], motion: Callable[[], bool] = lambda: True,
                 sound: Callable[[], bool] = lambda: True, rng: random.Random | None = None,
                 ops: Callable[[], list[dict]] | None = None, pics: Path | None = None):
        self.steps, self.motion, self.sound = steps, motion, sound
        self.ops = ops  # 做过的每一个真实操作（live.Run.ops）：声音只按它出，一下一声
        self._ops_seen: int | None = None
        self.rng = rng or random.Random()
        self._pace, self._you_pace = sounds.KeyPace(self.rng), sounds.KeyPace(self.rng)  # 帮手打的字、你打的字
        self.cur: dict | None = None        # 和页面 S.cursor 一样：有 keys 是照路线游，没有是滑过去
        self.ripples: list[tuple[float, float, float]] = []
        self.typed: dict | None = None      # 打字标签 {text, t, last, step}
        self.press: dict | None = None      # 正按着的（长按、拖动）
        self.presses: list[dict] = []       # 松开了、正在淡出的
        self.hovers: list[tuple[float, float, float]] = []
        self.tags: list[dict] = []          # 鼠标旁的小标签：{text, x, y, t, until, color, row}
        self.touch = touch_points.TouchPoints()
        self.shot = shot_frame.ShotFrame(pics)  # 正在截图：框住的那块、快门
        self.morph = touch_points.Morph()
        self.idle = touch_points.AutoHide()
        self._wheel: dict | None = None
        self._kbd: dict | None = None
        self._focus: dict | None = None     # 正在哪个输入光标处打字（最近一次的 typed）；用着鼠标、手指时是 None
        self._seen: list[tuple[int, bool, int]] = []
        self._step: tuple | None = None  # 现在跟的是哪一步（第几步、位置）
        self._hand: tuple | None = None  # 按着挪时光标跟着真实位置走：这一步的光标不再照步骤的位置摆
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
        self._step = (len(steps), tuple(last.at) if last is not None and last.at else None)
        area = getattr(last, "touch", None)
        if last is not None and (area or last.at):  # 在触屏上滚动的步骤没有 at，只有触屏的画面在哪
            self.morph.aim(area, last.at)
        if last is not None and last.at and self._hand != self._step and not getattr(last, "drag", None):  # 拖动只跟真实的手
            if last.glide:
                self._glide(last.glide, (len(steps), tuple(last.glide[0]), tuple(last.glide[-1])), now)
            else:
                self._move(float(last.at[0]), float(last.at[1]), now)
        for i, st in enumerate(steps if self._primed else []):
            old = self._seen[i] if i < len(self._seen) and self._seen[i][0] == id(st) else (id(st), False, 0)
            if len(st.typed) > old[2]:
                keep = self.typed is not None and self.typed["step"] == i
                self.typed = {"text": st.typed, "t": self.typed["t"] if keep else now, "last": now, "step": i,
                              "caret": st.caret, "touch": st.touch}
                self._focus = self.typed
                self.tags, self._kbd = [g for g in self.tags if g["row"] != 1], None  # 键盘那一行换成打的字
        self._seen = [(id(st), bool(st.hit), len(st.typed)) for st in steps]
        self._primed = True
        sounds += self._op_sounds(now)
        return self._state(now), sounds

    def _op_sounds(self, now: float) -> list[tuple[float, np.ndarray]]:
        """新做的每一个操作一声（按它真正发生的时刻；第一次只记下已有的，中途开始录不补放）。"""
        try:
            ops = list(self.ops() or []) if self.ops is not None else []
        except Exception:  # noqa: BLE001
            ops = []
        last = ops[-1]["n"] if ops else 0
        if self._ops_seen is None:
            self._ops_seen = last
            return []
        fresh = [o for o in ops if o["n"] > self._ops_seen]
        self._ops_seen = max(self._ops_seen, last)
        out: list[tuple[float, np.ndarray]] = []
        for o in fresh:
            if not o.get("you"):  # 你在输入框里打的字：只出声，标签由场景页画在输入框的光标旁边
                self._fx(o, now)
        fresh = [o for o in fresh if o.get("kind") not in ("move", "frame")]  # 按着挪、框住要截的地方不出声
        for n, o in enumerate(fresh):
            gap = TYPE_GAP if o.get("kind") == "type" else KEY_GAP
            # 记着发生时刻的按那一刻放；你打的字排在接下来几秒里（照人打字的速度，和场景页上一个一个打出来对得上）
            at = o.get("t") if isinstance(o.get("t"), float) and now - 1.0 <= o["t"] <= now + AHEAD else now + n * gap
            pace = self._you_pace if o.get("you") else self._pace
            made = self._sound(o.get("kind", "click"), at, pace, label=o.get("label", ""), text=o.get("text", ""),
                               dy=int(o.get("dy") or 0) or (0 if o.get("dx") else 3), dx=int(o.get("dx") or 0),
                               button=o.get("button") or "left", count=int(o.get("count") or 1))
            out += [(t, w * YOU_GAIN) for t, w in made] if o.get("you") else made
        return out

    def _tag(self, text: str, x: float, y: float, now: float, until: float, color, row: int = 0) -> dict:
        self.tags = [g for g in self.tags if g["row"] != row]
        g = {"text": text, "x": x, "y": y, "t": now, "until": until, "color": color, "row": row}
        self.tags.append(g)
        return g

    def _fx(self, o: dict, now: float) -> None:
        """一个真实操作的特效（页面 opFx）：画在光标此刻的位置。打字的标签跟着步骤里打出来的字走。"""
        if o.get("kind") in ("frame", "shutter"):  # 截图：光标移过去、拉出框
            begins = o.get("kind") == "frame" and bool(o.get("box")) and (self.shot.box is None or self.shot.shot is not None)
            self.shot.add(o, now)
            if begins:
                self._pull(o["box"], now)
            return
        if o.get("kind") == "type":  # 活动区域：打字、按键时是输入光标，一用鼠标、手指就换成它们
            self._focus = self.typed
        elif o.get("kind") != "key":
            self._focus = None
        if o.get("kind") == "touch" or o.get("touch"):
            end = self.touch.add(o, now)
            if end is not None:
                self._rest_at(*end, now)
            if o.get("kind") not in ("key", "type"):
                return
        if o.get("kind") == "move":
            self.touch.move(float(o.get("x", 0.0)), float(o.get("y", 0.0)), now)
        if o.get("kind") == "move":  # 按着挪：光标照真实位置走（按着的路线在 _state 里跟着光标记）
            to = (float(o.get("x", 0.0)), float(o.get("y", 0.0)))
            f = self._pos(now) if self.cur else {"x": to[0], "y": to[1]}
            if not self.motion():  # 「显示操作效果」关着：系统箭头滑过去
                born = self.cur["born"] if self.cur else now
                self.cur = {"x": to[0], "y": to[1], "fx": f["x"], "fy": f["y"], "t": now, "born": born}
                self._hand = self._step
                return
            self.cur = {"keys": [(f["x"], f["y"], 0.0), (*to, HAND_SEC)], "key": ("hand", o.get("n")), "t": now,
                        "born": self.cur["born"] if self.cur else now, "dir": self.cur.get("dir") if self.cur else None,
                        "last": self.cur.get("last") if self.cur else None,
                        "turn_from": self.cur.get("turn_from") if self.cur else None}
            self._hand = self._step
            return
        if self.cur is None or o.get("kind") == "type":
            return
        p = self._pos(now)
        x, y = p["x"], p["y"]
        kind, button = o.get("kind", "click"), o.get("button") or "left"
        color = BUTTON_COLOR.get(button, CLICK_COLOR)
        if kind in ("click", "double"):
            self.ripples.append((x, y, now, color, kind == "double"))
            text = f"{BUTTON_TEXT.get(button, '')}双击" if kind == "double" else BUTTON_TEXT.get(button)
            if text:
                self._tag(text, x, y, now, now + 0.6, color)
        elif kind == "press":
            self.press = {"x": x, "y": y, "t": now, "color": color, "path": [(x, y)], "released": None, "dragged": False}
        elif kind == "release" and self.press is not None:
            pr, self.press = self.press, None
            pr["path"].append((x, y))
            pr["released"] = now
            pr["dragged"] = pr["dragged"] or self._dragged(pr)
            self.presses.append(pr)
            self._tag("拖动" if pr["dragged"] else f"长按 {now - pr['t']:.1f} 秒", x, y, now, now + 0.7, color)
        elif kind == "scroll":
            dy, dx = int(o.get("dy") or 0), int(o.get("dx") or 0)
            w = self._wheel
            if not (w and now < w["tag"]["until"] + 0.6 and w["dy"] * dy >= 0 and w["dx"] * dx >= 0):
                w = self._wheel = {"dy": 0, "dx": 0, "tag": self._tag("", x, y, now, now + WHEEL_SEC, HOVER_COLOR)}
            w["dy"] += dy
            w["dx"] += dx
            parts = [f"{'↓' if w['dy'] > 0 else '↑'} {abs(w['dy'])}" if w["dy"] else "",
                     f"{'→' if w['dx'] > 0 else '←'} {abs(w['dx'])}" if w["dx"] else ""]
            w["tag"].update(text="滚动  " + ("  ".join(q for q in parts if q) or "0"), x=x, y=y, until=now + WHEEL_SEC)
            if w["tag"] not in self.tags:
                self.tags.append(w["tag"])
        elif kind == "key":
            k = self._kbd if self._kbd and now < self._kbd["tag"]["until"] + 1.0 else \
                {"items": [], "tag": self._tag("", x, y, now, now + KBD_SEC, (230, 230, 230), row=1)}
            k["items"] = [*k["items"], key_name(str(o.get("label") or ""))][-3:]
            k["tag"].update(text="按键  " + " → ".join(k["items"]), x=x, y=y, until=now + KBD_SEC,
                            **{key: (self._focus or {}).get(key) for key in ("caret", "touch")})
            if k["tag"] not in self.tags:
                self.tags.append(k["tag"])
            self._kbd, self.typed = k, None
        elif kind == "hover":
            self.hovers.append((x, y, now))
            self._tag("悬停", x, y, now, now + HOVER_SEC, HOVER_COLOR)

    def _rest_at(self, x: float, y: float, now: float) -> None:
        """手指抬起后停在哪：这一步的光标不再照步骤的位置摆。"""
        c = self.cur
        self.cur = {"keys": [(x, y, 0.0), (x, y, 0.0)], "key": ("touch", now), "t": now,
                    "born": c["born"] if c else now, "dir": None, "last": None}
        self._hand = self._step

    @staticmethod
    def _dragged(pr: dict) -> bool:
        x0, y0 = pr["path"][0]
        return any(math.hypot(x - x0, y - y0) > DRAG_SLOP for x, y in pr["path"])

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

    def _pull(self, box: list[float], now: float) -> None:
        """截图：光标游到要截的那块的左上角，再拉到右下角（页面 pullCursor）。这一步的光标不再照步骤的位置摆。"""
        at = self._pos(now) if self.cur else {"x": shot_frame.START[0], "y": shot_frame.START[1]}
        born = self.cur["born"] if self.cur else now
        self.cur = {"keys": shot_frame.pull_path((at["x"], at["y"]), box), "key": ("shot", now), "t": now, "born": born,
                    "dir": self.cur.get("dir") if self.cur else None, "last": None, "arrow": not self.motion()}
        self._hand = self._step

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
        life = lambda r: DOUBLE_SEC if r[4] else CLICK_SEC  # noqa: E731
        self.ripples = [r for r in self.ripples if now - r[2] < life(r)]
        out: dict = {"ripples": [[round(r[0], 5), round(r[1], 5), round((now - r[2]) / life(r), 3), list(r[3]), r[4]]
                                 for r in self.ripples]}
        pos, alpha, idle = None, 1.0, None
        if self.cur is not None:
            pos = self._pos(now)
            alpha = round(min(1.0, (now - self.cur["born"]) / 0.2), 3)
            down = self.touch.down(now)
            finger = self.morph.tick(now, (pos["x"], pos["y"]), down)
            going = pos["still"] < 0 if "keys" in self.cur else now - self.cur["t"] < CURSOR_SEC
            shown = self.idle.tick(now, down or going or finger < 1)
            if finger >= 1:
                if shown:
                    idle = (pos["x"], pos["y"], round(alpha * shown, 3))
            elif "keys" in self.cur and self.motion():
                out["dart"] = {**self._dart(pos, now, alpha), "m": round(finger, 3)}
            elif "keys" not in self.cur or self.cur.get("arrow"):  # 「显示操作效果」关着：系统箭头走同一条路
                out["arrow"] = {"x": round(pos["x"], 5), "y": round(pos["y"], 5), "a": alpha}
        fingers = self.touch.state(now, idle)
        if fingers:
            out["fingers"] = fingers
        if self.press is not None and pos is not None:  # 按着的时候路线跟着光标走
            last = self.press["path"][-1]
            if math.hypot(pos["x"] - last[0], pos["y"] - last[1]) > 0.0005:
                self.press["path"].append((pos["x"], pos["y"]))
            self.press["dragged"] = self.press["dragged"] or self._dragged(self.press)
        self.presses = [pr for pr in self.presses if now - pr["released"] < PRESS_FADE]
        out["presses"] = [{"path": [[round(x, 5), round(y, 5)] for x, y in pr["path"]], "dragged": pr["dragged"],
                           "held": round((pr["released"] or now) - pr["t"], 2), "color": list(pr["color"]),
                           "a": round(1.0 if pr["released"] is None else 1 - (now - pr["released"]) / PRESS_FADE, 3)}
                          for pr in [*self.presses, *([self.press] if self.press else [])]]
        self.hovers = [h for h in self.hovers if now - h[2] < HOVER_SEC + 0.3]
        out["hovers"] = [[round(x, 5), round(y, 5), round(now - t, 3), _fade(now, t, 0.15, 0, t + HOVER_SEC + 0.3, 0.3)]
                         for x, y, t in self.hovers]
        self.tags = [g for g in self.tags if now < g["until"] + TAG_FADE]
        out["tags"] = [{"text": g["text"], "x": round(g["x"], 5), "y": round(g["y"], 5), "row": g["row"],
                        "caret": g.get("caret"), "touch": g.get("touch"),
                        "color": list(g["color"]), "a": _fade(now, g["t"], 0.1, 0.2, g["until"] + TAG_FADE, TAG_FADE)}
                       for g in self.tags if g["text"]]
        typing = self.typed is not None and now - self.typed["last"] < TYPED_SEC + TYPED_FADE
        if typing:
            ty = self.typed
            out["typed"] = {"text": typed_text(ty["text"]), "x": round(pos["x"], 5) if pos else None,
                            "y": round(pos["y"], 5) if pos else None, "caret": ty["caret"], "touch": ty["touch"],
                            "a": _fade(now, ty["t"], 0.1, 0.2, ty["last"] + TYPED_SEC + TYPED_FADE, TYPED_FADE)}
        if (shot := self.shot.state(now)) is not None:
            out["shot"] = shot
        busy = any(out[k] for k in ("ripples", "presses", "hovers", "tags"))
        if not busy and not any(k in out for k in ("dart", "arrow", "typed", "fingers", "shot")):
            return None
        return out

    def _dart(self, pos: dict, now: float, alpha: float) -> dict:
        """飞镖：朝向跟着这一帧挪的方向；游时摆尾；到了冲过一点再弹回；停着轻轻浮（偏移按直播窗的点算）。"""
        c = self.cur
        px, py = pos["x"] * REF_WIDTH, pos["y"] * REF_WIDTH   # 只用来算方向和快慢
        sp = math.hypot(px - c["last"][0], py - c["last"][1]) if c["last"] else 0.0
        turn_from = c.get("turn_from") or (px, py)  # 朝向只跟够大的挪动转：补的一两个像素不让它掉头
        if pos["still"] < 0 and math.hypot(px - turn_from[0], py - turn_from[1]) > TURN_MIN:
            c["dir"] = math.atan2(py - turn_from[1], px - turn_from[0])
            turn_from = (px, py)
        c["turn_from"] = turn_from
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
        calm = 1 - self.morph.at  # 变成触点时摆动、漂浮一起收住
        ox, oy, tilt, w = ox * calm, oy * calm, tilt * calm, w * calm
        rot = d - TIP_REST + math.sin(now * 8) * 0.07 * w + tilt
        return {"x": round(pos["x"], 5), "y": round(pos["y"], 5), "ox": round(ox, 2), "oy": round(oy, 2),
                "rot": round(rot, 4), "a": alpha}

    def _sound(self, kind: str, at: float, pace: sounds.KeyPace, **kw) -> list[tuple[float, np.ndarray]]:
        if not self.sound():
            return []
        from .audio import resample
        return [(at + delay, resample(sounds.pick(name, self.rng) * VOLUME * gain, sounds.RATE))
                for name, delay, gain in pace.fit(sounds.cues(kind, kw), at)]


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
    s = w / DRAW_WIDTH
    if shot := state.get("shot"):
        shot_frame.draw(rgb, shot, s, lambda text, cx, cy, a: _pill(rgb, text, cx, cy, a, s))
    for hx, hy, age, a in state.get("hovers") or []:
        cx, cy = hx * w, hy * h
        _patch(rgb, cx, cy, 30 * s, lambda put, ox, oy, cx=cx, cy=cy, age=age, a=a: _hover(put, cx - ox, cy - oy, age, a, s))
    for r in state.get("ripples") or []:
        x, y, t = r[:3]
        color, double = (tuple(r[3]) if len(r) > 3 else CLICK_COLOR), (r[4] if len(r) > 4 else False)
        cx, cy = x * w, y * h
        _patch(rgb, cx, cy, 60 * s,
               lambda put, ox, oy, cx=cx, cy=cy, t=t, c=color, d=double: _ripple(put, cx - ox, cy - oy, t, s, c, d))
    for pr in state.get("presses") or []:
        pts = [(x * w, y * h) for x, y in pr["path"]]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        mx, my = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        pad = max(max(xs) - min(xs), max(ys) - min(ys)) / 2 + 40 * s
        _patch(rgb, mx, my, pad, lambda put, ox, oy, pts=pts, pr=pr: _press(put, [(x - ox, y - oy) for x, y in pts], pr, s))
    if f := state.get("fingers"):
        touch_points.draw(lambda cx, cy, pad, paint: _patch(rgb, cx, cy, pad, paint), f, w, h, s)
    if d := state.get("dart"):
        cx, cy = d["x"] * w + d["ox"] * s, d["y"] * h + d["oy"] * s
        _patch(rgb, cx, cy, 50 * s, lambda put, ox, oy: _dart(put, cx - ox, cy - oy, d["rot"], s, d["a"], d.get("m", 0.0)))
    if a := state.get("arrow"):
        ax, ay = a["x"] * w, a["y"] * h
        _patch(rgb, ax + 10 * s, ay + 12 * s, 30 * s, lambda put, ox, oy: _arrow(put, ax - ox, ay - oy, s, a["a"]))
    for g in state.get("tags") or []:
        font = _font(max(8, round(13 * s)))
        half = (font.getlength(g["text"]) + 24 * s + 14 * s) / 2
        gap = 6 * s
        tx = min(max(g["x"] * w + 20 * s + half, half + gap), w - half - gap)
        tyy = min(g["y"] * h + (14 + g["row"] * 30) * s, h - 19 * s)
        if g.get("caret"):
            tx, tyy = by_caret(g["caret"], g.get("touch"), half, w, h, s)
        _pill(rgb, g["text"], tx, tyy, g["a"], s, tuple(g["color"]))
    if ty := state.get("typed"):
        half = (_font(max(8, round(13 * s))).getlength(ty["text"]) + 24 * s) / 2
        gap = 6 * s
        tx = min(max(ty["x"] * w + 20 * s + half, half + gap), w - half - gap) if ty.get("x") is not None else w / 2
        tyy = min(ty["y"] * h + 44 * s, h - 19 * s) if ty.get("y") is not None else h - 24 * s
        if ty.get("caret"):
            tx, tyy = by_caret(ty["caret"], ty.get("touch"), half, w, h, s)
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

    def put(fn, blur: float = 0.0, glow: tuple[int, int, int] | None = None) -> None:
        layer = Image.new("RGBA", holder["img"].size, (0, 0, 0, 0))
        fn(ImageDraw.Draw(layer))
        if blur:
            layer = layer.filter(ImageFilter.GaussianBlur(blur))
        if glow:  # 模糊会混进透明处的黑色：只取模糊后的浓淡，颜色用光晕自己的
            tinted = Image.new("RGBA", layer.size, glow)
            tinted.putalpha(layer.getchannel("A"))
            layer = tinted
        holder["img"] = Image.alpha_composite(holder["img"], layer)

    paint(put, x0, y0)
    rgb[y0:y1, x0:x1] = np.asarray(holder["img"].convert("RGB"))


def _ring(x, y, r, width, color):  # 线宽以半径为中心往两边长（canvas 的 stroke）
    return lambda g: g.ellipse((x - r - width / 2, y - r - width / 2, x + r + width / 2, y + r + width / 2),
                               outline=color, width=max(1, round(width)))


def _dot(x, y, r, color):
    return lambda g: g.ellipse((x - r, y - r, x + r, y + r), fill=color)


def _ripple(put, x: float, y: float, t: float, s: float, color=CLICK_COLOR, double: bool = False) -> None:
    e = 1 - (1 - t) ** 3
    r = (8 + 24 * e) * s
    put(_ring(x, y, r, 5 * s, (255, 255, 255, int(255 * (1 - t) * 0.85))))
    put(_ring(x, y, r, 3 * s, (*color, int(255 * (1 - t)))))
    if double:  # 第二圈稍晚一点、小一点：两下点击
        t2 = max(0.0, t - 0.25) / 0.75
        if t2 > 0:
            r2 = (6 + 16 * (1 - (1 - t2) ** 3)) * s
            put(_ring(x, y, r2, 4.5 * s, (255, 255, 255, int(255 * (1 - t2) * 0.85))))
            put(_ring(x, y, r2, 2.5 * s, (*color, int(255 * (1 - t2)))))
    d = max(0.0, 1 - 2 * t)
    if d:
        put(_dot(x, y, 6 * s, (255, 255, 255, int(255 * d * 0.85))))
        put(_dot(x, y, 4.5 * s, (*color, int(255 * d))))


def _press(put, pts: list, pr: dict, s: float) -> None:
    """按住：挪开了是拖动（起点一个点、沿路的线、末端一个圈），原地是长按（淡淡一圈 + 一秒转满的进度弧，满了停着 + 中心点）。"""
    color, a = tuple(pr["color"]), max(0.0, float(pr["a"]))
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    if pr["dragged"] and len(pts) > 1:
        for c, wd, op in (((255, 255, 255), 7 * s, 0.7), (color, 4 * s, 0.9)):
            put(lambda g, c=c, wd=wd, op=op: g.line(pts, fill=(*c, int(255 * op * a)), width=max(1, round(wd)), joint="curve"))
        put(_dot(x0, y0, 5 * s, (*color, int(255 * a))))
        put(_ring(x1, y1, 12 * s, 5 * s, (255, 255, 255, int(255 * 0.85 * a))))
        put(_ring(x1, y1, 12 * s, 3 * s, (*color, int(255 * a))))
        return
    r = 16 * s
    put(_ring(x0, y0, r, 2 * s, (*color, int(255 * 0.35 * a))))
    turn = 360 * min(1.0, pr["held"])
    box = (x0 - r - 2 * s, y0 - r - 2 * s, x0 + r + 2 * s, y0 + r + 2 * s)
    put(lambda g: g.arc(box, -90, -90 + max(2.0, turn), fill=(*color, int(255 * a)), width=max(1, round(4 * s))))
    put(_dot(x0, y0, 5 * s, (*color, int(255 * a))))


def _hover(put, x: float, y: float, age: float, a: float, s: float) -> None:
    r = (13 + 4 * math.sin(age / 1.2 * math.pi * 2)) * s  # 呼吸
    put(_ring(x, y, r, 2.5 * s, (*HOVER_COLOR, int(255 * 0.8 * a))))
    put(_dot(x, y, 3.5 * s, (*HOVER_COLOR, int(255 * 0.8 * a))))


def _dart(put, x: float, y: float, rot: float, s: float, alpha: float, m: float = 0.0) -> None:
    """m：0 是飞镖，1 是没按着的触点，中间是变形的样子。"""
    k = 0.27 * s
    shape = DART * 0.27 * (1 - m) + DOT * touch_points.IDLE_RADIUS * m
    c, sn = math.cos(rot), math.sin(rot)
    pts = [(x + (px * c - py * sn) * s, y + (px * sn + py * c) * s) for px, py in shape]
    a = int(255 * alpha)
    put(lambda g: g.polygon(pts, fill=(*DART_COLOR, int(a * 0.7 * (1 - m)))), blur=max(1.0, 26 * k / 2))   # 绿色光晕
    fill = int(a * (1 - (1 - touch_points.IDLE_ALPHA) * m))
    line = max(1, round((5 * 0.27 * (1 - m) + 3 * m) * s))
    put(lambda g: g.polygon(pts, fill=(*DART_COLOR, fill)))
    put(lambda g: g.line([*pts, pts[0], pts[1]], fill=(255, 255, 255, a), width=line, joint="curve"))


def _arrow(put, x: float, y: float, s: float, alpha: float) -> None:
    pts = [(x + px * s, y + py * s) for px, py in ARROW]
    a = int(255 * alpha)
    put(lambda g: g.polygon(pts, fill=(0, 0, 0, a), outline=(255, 255, 255, a), width=max(1, round(s))))


def _pill(rgb: np.ndarray, text: str, cx: float, cy: float, alpha: float, s: float, accent=None) -> None:
    """页面的标签：深色半透明圆角条、细白边、白字；accent = 左边一个彩色小圆点。"""
    if alpha <= 0:
        return
    font = _font(max(8, round(13 * s)))
    dot = 14 * s if accent else 0
    tw = font.getlength(text) + 24 * s + dot
    hh = 13 * s

    def paint(put, ox, oy):
        box = (cx - tw / 2 - ox, cy - hh - oy, cx + tw / 2 - ox, cy + hh - oy)
        put(lambda g: g.rounded_rectangle(box, radius=hh, fill=(24, 24, 27, int(255 * 0.88 * alpha)),
                                          outline=(255, 255, 255, int(255 * 0.24 * alpha)), width=max(1, round(s))))
        if accent:
            put(_dot(cx - tw / 2 + 16 * s - ox, cy - oy, 4 * s, (*accent, int(255 * alpha))))
        put(lambda g: g.text((cx + dot / 2 - ox, cy - oy), text, font=font, fill=(255, 255, 255, int(255 * alpha)),
                             anchor="mm"))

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
        self._ops: dict[str, list] = {}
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
        focus, got = self.workers()
        self._steps = {w: v[0] if isinstance(v, tuple) else v for w, v in got.items()}
        self._ops = {w: v[1] for w, v in got.items() if isinstance(v, tuple)}
        for wid in list(self._tracks):
            if wid not in self._steps:
                del self._tracks[wid]
        for wid in self._steps:
            track = self._tracks.get(wid)
            if track is None:
                track = self._tracks[wid] = CursorTrack(lambda w=wid: self._steps.get(w, []), lambda: False, self.sound,
                                                        ops=lambda w=wid: self._ops.get(w, []))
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
