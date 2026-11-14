"""把模拟里的每一帧画到一个窗口里，训练、测试的时候人能看到。

  python renderer.py [游戏 ...]        # 不给就把新类型、新接球、没见过的游戏轮着放一遍
窗口里按 q 跳到下一个游戏，Esc 退出。
"""
import random
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import grid_sim, lookahead

CELL = 34
FONT = ImageFont.truetype("/System/Library/Fonts/Hiragino Sans GB.ttc", 18)
SMALL = ImageFont.truetype("/System/Library/Fonts/Hiragino Sans GB.ttc", 14)
LOG_FONT = ImageFont.truetype("/System/Library/Fonts/Hiragino Sans GB.ttc", 15)


def with_log_panel(img, lines, scale):
    """画面放大 scale 倍，右边加一栏最近的日志（最多 22 行）。"""
    big = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    h = big.shape[0]
    im = Image.new("RGB", (big.shape[1] + 430, max(h, 400)), (28, 28, 28))
    im.paste(Image.fromarray(big), (0, 0))
    d = ImageDraw.Draw(im)
    for i, t in enumerate(lines[-22:]):
        d.text((big.shape[1] + 12, 8 + i * 20), t, font=LOG_FONT, fill=(220, 220, 220))
    return np.array(im)
C = {"bg": (24, 24, 24), "grid": (36, 36, 36), "wall": (120, 120, 120), "me": (255, 220, 40), "body": (40, 180, 70),
     "coin": (255, 200, 0), "chase": (240, 60, 60), "patrol": (255, 140, 40), "fall": (150, 100, 60), "lane": (70, 130, 255),
     "turret": (190, 80, 255), "bullet": (255, 255, 255), "ball": (240, 240, 240), "fruit": (255, 70, 90),
     "invader": (90, 230, 120), "shot": (80, 230, 255), "pit": (0, 0, 0), "spike": (200, 200, 220),
     "warn": (110, 60, 60), "hot": (255, 90, 30)}
LEGEND = [("me", "我"), ("coin", "目标"), ("chase", "追兵"), ("bullet", "子弹"), ("wall", "墙"), ("spike", "陷阱")]
_open = set()
CN = {"whack": "打地鼠", "bullet_hell": "弹幕", "highway": "马路捡钱", "haunted": "鬼屋（迷宫+追兵+坑）",
      "multiball": "双球弹板", "fruit_rain": "果子雨", "juggle": "弹球+接果子", "pacman": "吃豆人",
      "snake_chase": "贪吃蛇+追兵", "crossing": "过马路", "paddle": "弹板接球", "invaders": "打外星人",
      "trapfield": "陷阱地", "snake": "贪吃蛇", "snake_walls": "有墙贪吃蛇"}


# 演示 / 调试窗口只在单独调试时开（RP_SHOW=1）。工作室里控制器在后台跑：开窗口会把你的全屏顶掉
SHOW = bool(__import__("os").environ.get("RP_SHOW"))


def _quiet(front):
    """调试窗口不抢焦点（不把你从全屏里顶出来），但想看时找得到：
    照常在程序坞和 Cmd+Tab 里（点开就看到），只是窗口放到别的窗口后面；开窗口那一下要是抢了焦点，还给原来的程序。"""
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApplication
        app = NSApplication.sharedApplication()
        for w in app.windows():
            w.orderBack_(None)
        if front is not None and not front.isActive():
            front.activateWithOptions_(0)
    except Exception:  # 调试窗口没管住也不能影响玩
        pass


def _frontmost():
    if sys.platform != "darwin":
        return None
    try:
        from AppKit import NSWorkspace
        return NSWorkspace.sharedWorkspace().frontmostApplication()
    except Exception:
        return None


def show(img_rgb, name="游戏画面"):
    if not SHOW:
        return
    if name not in _open:
        front = _frontmost()                     # 开窗口前你在用的程序：开完把焦点还给它
        cv2.namedWindow(name, cv2.WINDOW_AUTOSIZE)
        cv2.imshow(name, cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR))
        cv2.waitKey(1)
        _quiet(front)
        _open.add(name)
        return
    cv2.imshow(name, cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR))


def draw_world(w, title, info):
    W, H = w.w * CELL, w.h * CELL
    im = Image.new("RGB", (max(W, 460) + 20, H + 96), C["bg"])
    d = ImageDraw.Draw(im)
    ox, oy = 10, 60
    d.text((10, 6), title, font=FONT, fill=(235, 235, 235))
    d.text((10, 32), info, font=SMALL, fill=(170, 170, 170))

    def box(x, y, col, pad=2, r=4):
        d.rounded_rectangle([ox + x * CELL + pad, oy + y * CELL + pad, ox + (x + 1) * CELL - pad, oy + (y + 1) * CELL - pad], r, fill=col)

    def dot(x, y, col, rad=7):
        cx, cy = ox + x * CELL + CELL // 2, oy + y * CELL + CELL // 2
        d.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=col)

    for x in range(w.w):
        for y in range(w.h):
            d.rectangle([ox + x * CELL, oy + y * CELL, ox + (x + 1) * CELL - 1, oy + (y + 1) * CELL - 1], outline=C["grid"])
    for (x, y) in w.walls:
        box(x, y, C["wall"], 1, 2)
    for (x, y) in w.pits:
        box(x, y, C["pit"], 3)
        d.rectangle([ox + x * CELL + 3, oy + y * CELL + 3, ox + (x + 1) * CELL - 4, oy + (y + 1) * CELL - 4], outline=(90, 90, 90))
    for c in w.spikes:
        if grid_sim.spike_up(w, c):
            box(*c, C["spike"], 6, 2)
    for e in w.enemies:
        if e.kind in ("beam", "bomb"):
            for c in e.cells:
                box(*c, C["warn"] if e.timer > 0 else C["hot"], 1, 2)
    for g in w.goals:
        if w.catch_mode:
            d.rectangle([ox + g[0] * CELL + 4, oy + g[1] * CELL + CELL - 6, ox + (g[0] + 1) * CELL - 4, oy + g[1] * CELL + CELL - 3], fill=C["coin"])
        else:
            dot(*g, C["coin"], 8)
    for e in w.enemies:
        if e.kind in ("bullet", "shot"):
            dot(e.x, e.y, C[e.kind], 4)
        elif e.kind in ("ball", "fruit"):
            dot(e.x, e.y, C[e.kind], 9)
        elif e.kind in C:
            box(e.x, e.y, C[e.kind], 4)
    for i, (x, y) in enumerate(w.body):
        box(x, y, C["me"] if i == 0 else C["body"], 2 if i == 0 else 3)
    lx = 10
    for k, name in LEGEND:
        d.rectangle([lx, H + oy + 12, lx + 12, H + oy + 24], fill=C[k])
        d.text((lx + 16, H + oy + 8), name, font=SMALL, fill=(170, 170, 170))
        lx += 70
    return np.array(im)


def watch(game, policy, label, ticks=150, fps=10, seed=None):
    rng = random.Random(seed if seed is not None else random.randrange(10 ** 6))
    w = grid_sim.make(game, rng)
    for t in range(ticks):
        state = "死了" if w.dead else "过关" if w.won else f"第 {t} 帧"
        show(draw_world(w, f"{CN.get(game, game)}  ·  {label}", f"得分 {w.score}   {state}"))
        k = cv2.waitKey(int(1000 / fps)) & 0xFF
        if k == 27:
            raise SystemExit
        if k == ord("q") or w.dead or w.won:
            break
        m, f = policy(w)
        grid_sim.step(w, m, f)
    show(draw_world(w, f"{CN.get(game, game)}  ·  {label}", f"得分 {w.score}   {'死了' if w.dead else '过关' if w.won else '时间到'}"))
    cv2.waitKey(900)
    return w


if __name__ == "__main__":
    gs = sys.argv[1:] or grid_sim.NEW_KINDS + grid_sim.NEW_CATCH + grid_sim.TEST_GAMES
    for g in gs:
        watch(g, lookahead.decide, "前瞻搜索+价值网络（这个游戏从没练过）")
    cv2.destroyAllWindows()
