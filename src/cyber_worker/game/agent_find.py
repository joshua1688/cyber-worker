"""找自己：按键试出画面上哪个是我、我长什么样、等画面变化"""

import os
import time

import cv2
import numpy as np

from . import env
from .color_names import color_name
from .entity_model import primary
from .grid_sim import DELTA

LOOK_MATCH = 0.1           # 按样子找「我」：差异（0 = 一模一样）小于这个才算找到


def cell_color(img, cx, cy, size, skip, bgs):
    """单元格主色（dominant color）：以 (cx, cy) 为中心、边长一格的区域内，排除背景调色板和 skip 后出现最多的颜色。
    与 entity_model.grid 的单元格外观编码一致；单像素采样会落在高光或背景上，导致自身识别失败。"""
    h = max(1, size // 2)
    tile = img[max(0, cy - h):cy + h, max(0, cx - h):cx + h].reshape(-1, 3)
    if not len(tile):
        return None
    vals, n = np.unique(tile, axis=0, return_counts=True)
    for i in np.argsort(-n):
        v = tuple(int(t) for t in vals[i])
        if v == skip or any(sum(abs(a - int(b)) for a, b in zip(v, bg)) < 30 for bg in bgs):
            continue
        return v
    return None


def _moved_along(a, b, ex, ey):
    """两个点之间的位移是不是沿着按键方向、大约一格（8 像素以上，横向几乎不偏）。"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    along, side = (dy * ey, dx) if ey else (dx * ex, dy)
    return along > 8 and abs(side) < 4


def grid_edges(a0, a1, center, c, limit):
    """一个方向上的格子线：经过 center 那一格的格子线里，离 a0、a1 最近的两条，不超出画面（0 到 limit）。"""
    phase = (center - c / 2) % c                # 格子线的位置除以一格大小的余数
    start = phase + round((a0 - phase) / c) * c
    end = phase + round((a1 - phase) / c) * c
    while start < 0:
        start += c
    while end > limit:
        end -= c
    if end - start < c:                         # 框太小：至少留一格
        end = start + c
    return int(round(start)), int(round(end))


class FindMeMixin:
    """GameAgent 的一部分（mixin）：找自己：按键试出画面上哪个是我、我长什么样、等画面变化"""

    def new_front(self, prev, nb):
        """这一帧新占上的那一块（上一帧是背景、这一帧不是）：中心和主色。没有就 None。"""
        pal = getattr(self, "bgs", None) or [self.bg]
        fg = lambda img: np.all([np.abs(img.astype(int) - np.array(b)).sum(2) > 30 for b in pal], axis=0)
        new = (fg(nb) & ~fg(prev)).astype(np.uint8)
        k, lab, st, cen = cv2.connectedComponentsWithStats(new)
        if k <= 1:
            return None
        j = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
        if st[j, cv2.CC_STAT_AREA] < 40:
            return None
        vals, n = np.unique(nb[lab == j], axis=0, return_counts=True)
        return (float(cen[j][0]), float(cen[j][1])), tuple(int(v) for v in vals[n.argmax()])

    def snap_box(self):
        """知道一格多大以后，把游戏区域对齐成整数个格子（右下角为准：左上可能有一条网格线被当成了外面）。"""
        x0, y0, x1, y1 = self.box
        c = self.cell
        at = getattr(self, "me_at", None)
        if at is not None:                          # 按键时亲眼看到的蛇头正好占一格：格子线以它为准，不靠框的边碰巧对上
            h, w = self.slow.latest()[0].shape[:2]
            (bx0, bx1), (by0, by1) = grid_edges(x0, x1, at[0], c, w), grid_edges(y0, y1, at[1], c, h)
            self.box = (bx0, by0, bx1, by1)
            self.say(f"格子对齐：按蛇头（{at[0]:.0f}, {at[1]:.0f}）对齐，区域 {self.box}，一格 {c} 像素")
        else:                                       # 没认出蛇头在哪：照旧从框的右下角往回数
            nx, ny = round((x1 - x0) / c), round((y1 - y0) / c)
            nx -= x1 - nx * c < 0                   # 多算的那一格会伸出画面外（左边成了负数）：少算一格
            ny -= y1 - ny * c < 0
            self.box = (x1 - nx * c, y1 - ny * c, x1, y1)
        self.trim_box()
        self.save_grid_picture()
        self.fast.stop()
        self.fast = (env.CroppedFrames(self.slow, self.box) if isinstance(self.slow, env.PolledFrames)
                     else env.stream(self.win, rect=self.box, fps=60))
        self._used_t = 0.0

    def trim_box(self):
        """对齐到网格线时可能往外多算一行 / 一列（框的边离外面那条线更近），把棋盘外的说明文字、分数栏也算成了格子，
        里面的字被当成东西去认、去碰。最外面一圈几乎看不到棋盘底色的，就是在棋盘外：去掉，每边最多两格。
        棋盘中间本身底色就不多的（背景是图）不动。"""
        rgb = self.slow.latest()[0]
        c, bg = self.cell, np.array(self.bg, dtype=int)
        x0, y0, x1, y1 = self.box
        share = lambda a: float((np.abs(a.astype(int) - bg).sum(-1) < 12).mean()) if a.size else 0.0   # 要卡得紧：棋盘外的深灰和深紫底色只差一点
        if share(rgb[y0 + c:y1 - c, x0 + c:x1 - c]) < 0.5:
            return
        cut = []
        for side in ("top", "bottom", "left", "right"):
            for _ in range(2):
                if (y1 - y0) < 3 * c or (x1 - x0) < 3 * c:
                    break
                strip = {"top": rgb[y0:y0 + c, x0:x1], "bottom": rgb[y1 - c:y1, x0:x1],
                         "left": rgb[y0:y1, x0:x0 + c], "right": rgb[y0:y1, x1 - c:x1]}[side]
                if share(strip) >= 0.2:
                    break
                if side == "top":
                    y0 += c
                elif side == "bottom":
                    y1 -= c
                elif side == "left":
                    x0 += c
                else:
                    x1 -= c
                cut.append(side)
        if cut:
            self.box = (x0, y0, x1, y1)
            self.say(f"格子去掉棋盘外的 {len(cut)} 格（{'、'.join(cut)}），区域 {self.box}")

    def save_grid_picture(self):
        """把这时的整窗画面连同划出来的格子线存成图（和这一次的日志同名，-grid.png）：格子对没对准一眼看得出。"""
        stem = getattr(self, "debug_stem", None)
        if stem is None:
            return
        try:
            img = self.slow.latest()[0][:, :, ::-1].copy()
            x0, y0, x1, y1 = self.box
            for x in range(x0, x1 + 1, self.cell):
                cv2.line(img, (x, y0), (x, y1), (0, 255, 255), 1)
            for y in range(y0, y1 + 1, self.cell):
                cv2.line(img, (x0, y), (x1, y), (0, 255, 255), 1)
            if getattr(self, "me_at", None):
                cv2.circle(img, (int(self.me_at[0]), int(self.me_at[1])), 4, (0, 0, 255), -1)
            cv2.imwrite(f"{stem}-grid.png", img)
        except Exception as e:
            self.say(f"存格子图失败：{e}")

    def remember_look(self, img, at):
        """按键确认「我」的那一帧：以它为中心截一格大小的图，当成「我长什么样」。之后靠样子跟，不靠某一个颜色。"""
        c = max(8, int(getattr(self, "cell", 0) or 0))
        x, y = int(round(at[0])), int(round(at[1]))
        x0, y0 = max(0, x - c // 2), max(0, y - c // 2)
        patch = img[y0:y0 + c, x0:x0 + c]
        self.me_look = patch.copy() if patch.shape[:2] == (c, c) else None

    def locate_me(self, per, b, near=None):
        """用「我长什么样」在画面上找我：有上一帧的位置就只在附近两格里找，四个朝向都试（转弯时样子会转）。
        找到返回所在的格子，样子对不上返回 None。"""
        look = getattr(self, "me_look", None)
        c = per.cell
        if look is None or look.shape[0] != c:
            return None
        x0 = y0 = 0
        area = b
        if near is not None:
            x0, y0 = max(0, (near[0] - 2) * c), max(0, (near[1] - 2) * c)
            area = b[y0:(near[1] + 3) * c, x0:(near[0] + 3) * c]
        if area.shape[0] < c or area.shape[1] < c:
            return None
        best, at = 1.0, None
        for k in range(4):
            t = np.ascontiguousarray(np.rot90(look, k))
            r = cv2.matchTemplate(area, t, cv2.TM_SQDIFF_NORMED)
            v, _, loc, _ = cv2.minMaxLoc(r)
            if v < best:
                best, at = v, loc
        if best > LOOK_MATCH:
            return None
        cx, cy = x0 + at[0] + c / 2, y0 + at[1] + c / 2
        return int(cx // c), int(cy // c)

    def me_cells(self, per, g, b):
        """「我」占着的格子：格子里「我」这个颜色的像素够多就算。「我」常常是头上那块高光，
        它不是格子的主色（主色和身子一样），所以不能只看每格主色。"""
        out = {c for c, v in g.items() if primary(v) == self.me}
        c = per.cell
        H, W = b.shape[0] // c, b.shape[1] // c
        m = np.all(b[:H * c, :W * c] == np.array(self.me, b.dtype), axis=2)
        n = m.reshape(H, c, W, c).sum(axis=(1, 3))
        out |= {(int(x), int(y)) for y, x in zip(*np.nonzero(n >= max(4, 0.02 * c * c)))}
        return out

    def new_look(self, per):
        """新的一局：背景调色板重新认（开局我还短，到处都有的颜色就是背景）；看不到上一局「我」的颜色就重新按键确认。"""
        _, b = self.board()
        self.bgs = per.bgs = env.bg_palette(b)
        self.bg = per.bg = self.bgs[0]
        g, _, _ = per.grid(b)
        # 和认「我」时（blobs）同一个标准：画面上这个颜色的像素够多就是同一套样子。
        # 只看每格主色不行：「我」常常是头上那块高光，主色却是和身子一样的颜色
        if self.locate_me(per, b) is not None or self.me_cells(per, g, b):
            return False
        if os.environ.get("RP_DEBUG"):
            from collections import Counter
            self.say(f"  [调试] 我={self.me} cell={per.cell} 格子里的主色={Counter(primary(v) for v in g.values()).most_common(6)}")
        self.say("这一局换了样子：重新按键确认哪个是我")
        if self.find_agent([self.keys] + [k for k in self.cands if k != self.keys], restart=False):
            per.me = self.me
            per.mine = {tuple(self.body_col)} if getattr(self, "body_col", None) else set()
            per.bgs, per.bg = self.bgs, self.bg     # 就在这一局确认的：背景就是刚才认的
            self.say(f"  认出新的「我」：{color_name(self.me)}" + (f"，身子是{color_name(self.body_col)}" if getattr(self, "body_col", None) else ""))
        return True

    def blobs(self, img):
        """每种颜色（不是底色）只有一块的：位置。"""
        out = {}
        vals, n = np.unique(img.reshape(-1, 3), axis=0, return_counts=True)
        for v, k in zip(vals, n):
            if k < 40 or min(np.abs(v.astype(int) - np.array(b)).sum() for b in (getattr(self, "bgs", None) or [self.bg])) < 30:
                continue
            m = np.all(img == v, axis=2).astype(np.uint8)
            c, _, st, cen = cv2.connectedComponentsWithStats(m)
            if c == 2:
                out[tuple(int(x) for x in v)] = cen[1]
        return out

    def wait_change(self, prev, timeout=1.0):
        t = time.time()
        while time.time() - t < timeout:
            _, b = self.board()
            if b.shape == prev.shape and (b != prev).any():
                return b
            time.sleep(0.01)
        return None

    # ---- 控制器验证按键：按一下，看谁跟着拐 ----
    def find_agent(self, cands, restart=True):
        """按键确认哪个是我。restart=False：不按重开（重开会换皮），就在正在进行的这一局里试。"""
        for keys in (cands + cands if restart else cands):   # 每套键试两遍：重来的那一下有时没跟上
            if restart:
                _, before = self.board()
                self.win.key(self.restart_key)
                self.wait_change(before, 1.0)        # 等画面真换成新的一局再试键：重开没生效就试，会误判「没反应」
            time.sleep(0.15)
            _, fresh = self.board()                # 重开可能换了一套皮：先按新画面认背景，再测按键
            self.bgs = env.bg_palette(fresh)
            self.bg = self.bgs[0]
            for d in ["up", "down", "left", "right"]:
                _, b0 = self.board()
                b1 = self.wait_change(b0, 0.3)
                if b1 is None:
                    b1 = b0                          # 开局停着、等按键才动：直接按键看谁走
                p0, p1 = self.blobs(b0), self.blobs(b1)
                ex, ey = DELTA[d]
                if any(_moved_along(p0[c], p1[c], ex, ey) for c in p1 if c in p0):
                    self.say(f"  [试键] {d}：本来就往这边走，跳过")
                    continue                         # 本来就在往这个方向动：按了也看不出是不是按键起的作用（主动性检测只认「改变了运动」）
                b2 = self.wait_change(b1, 0.3)
                pre1, pre2 = self.new_front(b0, b1), (self.new_front(b1, b2) if b2 is not None else None)
                if pre1 and pre2 and _moved_along(pre1[0], pre2[0], ex, ey):
                    self.say(f"  [试键] {d}：新占的格子本来就往这边走，跳过")
                    continue                         # 同色蛇头的情况：新占上的格子本来就在往这边走
                if b2 is not None:
                    b1, p1 = b2, self.blobs(b2)
                self.win.key(keys[d])
                prev, pprev = b1, p1
                fronts = []
                for _ in range(4):                  # 按键以后看接下来几步，有一步朝按的方向走就算
                    nb = self.wait_change(prev)
                    if nb is None:
                        break
                    pn = self.blobs(nb)
                    for col in pn:
                        if col in pprev and col in p0:
                            dx, dy = pn[col][0] - pprev[col][0], pn[col][1] - pprev[col][1]
                            along, side = (dy * ey, dx) if ey else (dx * ex, dy)
                            if along > 8 and abs(side) < 3:
                                step0 = np.hypot(*(p1[col] - p0[col]))
                                self.keys, self.me = keys, col
                                ox, oy = int(pprev[col][0]), int(pprev[col][1])     # 蛇头刚离开的那一格
                                self.body_col = cell_color(nb, ox, oy, int(round(along)), tuple(col),
                                                           getattr(self, "bgs", None) or [self.bg])
                                self.cell = int(round(along))
                                self.me_at = (self.box[0] + float(pn[col][0]), self.box[1] + float(pn[col][1]))  # 蛇头中心（窗口坐标）：对齐格子用
                                self.remember_look(nb, pn[col])
                                if restart:                         # 第一次才测「不按会不会自己跑」；局中重新确认时已经知道了，不能停下来等
                                    time.sleep(0.2)
                                    _, q0 = self.board()
                                    q1 = self.wait_change(q0, 0.8)          # 不按键，看它自己会不会接着跑
                                    self.auto = step0 > 1 or (q1 is not None and col in self.blobs(q1)
                                                              and np.hypot(*(self.blobs(q1)[col] - self.blobs(q0).get(col, self.blobs(q1)[col]))) > 8)
                                self.say(f"控制器验证：按 {keys[d]} 有反应，认出「我」，一格约 {self.cell} 像素，"
                                         f"{'不按也一直往前跑' if self.auto else '不按就不动'}")
                                return True
                    front = self.new_front(prev, nb)
                    if front and fronts and _moved_along(fronts[-1][0], front[0], ex, ey):
                        col = front[1]                       # 按键以后「新占上的那一块」一直朝按的方向走：那就是我的头（同色的蛇头也认得出）
                        self.keys, self.me = keys, col
                        self.body_col = col
                        self.cell = int(round(abs(front[0][0] - fronts[-1][0][0]) + abs(front[0][1] - fronts[-1][0][1])))
                        self.me_at = (self.box[0] + float(front[0][0]), self.box[1] + float(front[0][1]))
                        self.remember_look(nb, front[0])
                        self.auto = True
                        self.say(f"控制器验证：按 {keys[d]} 有反应，按「新占上的格子往哪走」认出「我」（头和身子同色），一格约 {self.cell} 像素")
                        return True
                    if front:
                        fronts.append(front)
                    prev, pprev = nb, pn
                self.say(f"  [试键] {d}：按 {keys[d]} 以后没看到往这边走（色块 {len(p0)}→{len(pprev)}，"
                         f"新占格子 {[f[0] for f in fronts]}）")
            self.say(f"  按 {keys} 没反应，换一套试")
        return False
