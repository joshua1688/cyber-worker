"""按看到的滑（sweep_look）：滑块调的是一块画面的样子（把图转正、让里外两圈对上、调到某个颜色……），没有缺口可对准。
按住滑块从头滑到尾，一路截下那块画面，拼成带编号的一张交给看图的模型挑最对的；在它前后细滑一遍再挑一次；
滑到挑中的位置，看画面和挑中的那张一样了再松手（松手就是交答案）。滑多少和画面怎么变的关系不用知道。
滑块转的是一整张图时（程序从这一遍截图认出来），改成程序按图上线条算出四个横平竖直的方向，画成大图让模型挑一张，
再按算出的「滑一格转几度」直接滑到那里：比一张张挑小图准、也快。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import suppress

import numpy as np

from cyber_worker.flow.agent.base import Driver, LiveError, Rect
from cyber_worker.flow.agent.common import DRAG_HOLD, human_drag, new_texts, on_screen
from cyber_worker.flow.agent.registry import Turn, tool
from cyber_worker.flow.agent.state import Run, Step
from cyber_worker.flow.agent.tools.look import label_of
from cyber_worker.flow.vision import sweep, turn

PAD = 0.04  # 截那块画面时四周多留一点（按它的大小）
SHOT_WAIT = 0.15  # 滑到一处后等这么久再截图：画面跟上
SEGMENT = 0.1  # 滑一小段用几秒
SAME = 4.0  # 滑到挑中的位置后，和挑中那张平均差不到这么多（0–255）才算到位
END_STEP = 0.25  # 量滑轨时每次往外多走认出的那段滑轨的几分之几
END_MAX = 4.0  # 最多试到认出的终点的几倍远
END_BISECT = 3  # 对半找滑块顶到头的那一点找几次（0.25 → 约 3%）
RECHECK = 2  # 松手前看着不对，排除它再挑最多几次
CHECK_SIDE = 360  # 松手前放大看的那一张多大（像素）
NO_CHANGE = 2.0  # 滑了一段，那块画面平均变不到这么多：没拖住，或者滑块不管这块
TURN_SIDE = 320  # 转图时给模型挑的四张大图每张多大（像素）
TURN_OFF = 2.0  # 转图时滑到算好的位置后还差超过这么多度，按差的再滑一次


class SweepTools:
    """LiveRunner 的一部分（mixin）：按看到的滑。"""

    # LiveRunner 上的这些由别的部分提供（这里只声明类型）
    locate_many: Callable[[bytes, list], list] | None
    pick_frame: Callable[..., int | None] | None
    check_frame: Callable[[bytes, str], bool | None] | None
    version: int
    _lock: threading.Lock
    _sleep: Callable[[float], None]
    _begin: Callable[..., Step]
    _mark: Callable[[Step, Rect, Rect | None], float]
    _touch: Callable[[], None]
    _settled: Callable[[Driver, dict], bool]

    def _sweep_look(self, run: Run, d, driver: Driver, screen: Rect) -> str:
        a = d.args
        look, end = str(a.get("look") or ""), str(a.get("to_look") or "")
        watch, want = str(a.get("watch") or ""), str(a.get("want") or "")
        if driver is None or self.locate_many is None or self.pick_frame is None or not hasattr(driver, "mouse_event"):
            return f"按看到的滑「{look}」失败：这里还滑不了"
        step = self._begin(run, f"找「{label_of(look)}」和「{label_of(watch)}」", d.think)
        import cv2
        try:
            geo, img = driver.geometry(), driver.capture()
            boxes = self.locate_many(cv2.imencode(".png", img)[1].tobytes(),
                                     [f"{look}（能按住拖动的那个把手、按钮）", end, watch])
        except (LiveError, OSError, ValueError, TypeError) as e:
            step.failed, step.think = True, str(e)
            return f"按看到的滑「{look}」失败：{e}"
        names = (look, end, watch)
        missing = "、".join(n for n, b in zip(names, boxes, strict=True) if b is None)
        if missing:
            step.failed, step.think = True, f"画面上没找到：{missing}"
            return f"按看到的滑「{look}」失败：画面上没找到 {missing}，换个说法（颜色、形状、在哪）再试"
        k, (H, W) = geo.scale or 1.0, img.shape[:2]
        centre = lambda b: (geo.x + (b[0] + b[2]) / 2 * W / k, geo.y + (b[1] + b[3]) / 2 * H / k)  # noqa: E731
        (sx, sy), (ex, ey) = centre(boxes[0]), centre(boxes[1])
        wb = boxes[2]
        pw, ph = (wb[2] - wb[0]) * W * PAD, (wb[3] - wb[1]) * H * PAD
        x0, y0 = max(0, int(wb[0] * W - pw)), max(0, int(wb[1] * H - ph))
        x1, y1 = min(W, int(wb[2] * W + pw)), min(H, int(wb[3] * H + ph))

        def grab() -> np.ndarray:
            return driver.capture()[y0:y1, x0:x1].copy()

        hand = [sx, sy]
        drawn = [sx, sy]  # 直播窗里画的手：往外试过头的那段不画，停在滑块顶到头的地方
        drag = self._begin(run, f"按住「{label_of(look)}」滑一遍看", d.think, "drag")
        self._sleep(self._mark(drag, screen, (sx - 4, sy - 4, 8, 8)))
        drag.drag = on_screen(screen, sx, sy)

        def go(p: float, show: float | None = None) -> np.ndarray:
            """手滑到滑轨上 p（0–1）的地方，等画面跟上，截那块画面。show：画面上画到哪（不给就是 p）。"""
            tx, ty = sx + (ex - sx) * p, sy + (ey - sy) * p
            q = p if show is None else show
            to = (sx + (ex - sx) * q, sy + (ey - sy) * q)
            if to != tuple(drawn):
                self._glide(drag, screen, drawn, to)
                drawn[:] = list(to)
            human_drag(driver, self._sleep, hand[0], hand[1], tx - hand[0], ty - hand[1], steps=4, seconds=SEGMENT)
            hand[:] = [tx, ty]
            self._sleep(SHOT_WAIT)
            return grab()

        seen: dict = {}
        driver.mouse_event("down", sx, sy)
        drag.hit = True
        self._touch()
        try:
            top = self._track_end(go, geo, sx, ex)
            spots = sweep.coarse(top)
            crops = [go(p) for p in spots]  # 量滑轨时手动过了，从头重截
            keep = sweep.distinct(crops)
            if len(keep) < 2 or _diff(crops[0], crops[keep[1]]) < NO_CHANGE:
                go(0.0)
                driver.mouse_event("up", *hand)
                drag.failed, drag.think = True, "滑了一遍，那块画面没跟着变"
                return (f"按看到的滑「{look}」：从头滑到尾，「{watch}」一直没变，多半没按住滑块，或者滑块调的不是它。"
                        "看清楚要按住的是哪个、跟着变的是哪块再试")
            turning = turn.rate(crops, spots)
            by_turn = self._by_turn(drag, crops[0], turning, top, want, go) if turning else None
            shown = [crops[i] for i in keep]
            rejected: list[int] = []  # 松手前看过、不对的（拼图里的编号，1 开始）
            checked = None
            pick: int | None = None
            if by_turn is not None:
                spot, checked, now, aim = by_turn
                pick = 0
            for _ in range(0 if by_turn is not None else 1 + RECHECK):
                pick = self._pick(drag, shown, want, rejected)
                if pick is None:
                    break
                rough = spots[keep[pick]]
                near = sweep.fine(rough, top)
                fine_crops = [go(p) for p in near]
                better = self._pick(drag, fine_crops, want)
                spot, aim = (near[better], fine_crops[better]) if better is not None else (rough, shown[pick])
                now = go(spot)
                if _diff(now, aim) > SAME:  # 回来时没停准（滑块有惯性、页面跟手慢）：再来一次
                    now = go(spot)
                checked = self._looks_right(drag, now, want)  # 松手就是交答案：先放大看一眼对不对
                if checked is not False:
                    break
                rejected += [i + 1 for i in (pick - 1, pick, pick + 1) if 0 <= i < len(shown) and i + 1 not in rejected]
            if pick is None or checked is False:
                go(0.0)
                driver.mouse_event("up", *hand)
                drag.failed, drag.think = True, "挑不出哪一张对"
                return (f"按看到的滑「{look}」：滑了一遍截了 {len(keep)} 张，"
                        + (f"挑出来的放大看都不是「{want}」" if checked is False else f"看不出哪一张是「{want}」")
                        + "，松手了。看清题目、换个说法写 want 再试")
            drag.record = {"looks": [look, end, watch], "want": want, "top": round(top, 2), "coarse": len(keep),
                           "turn": round(turning[0], 1) if by_turn is not None and turning else None,
                           "spot": round(spot, 3),
                           "off": round(_diff(now, aim), 1), "rejected": rejected, "checked": checked}
            seen = dict(driver.elements())  # 松手前读一次：松手后冒出来的提示才算新的
            self._sleep(DRAG_HOLD)
            driver.mouse_event("up", *hand)
        except LiveError as e:
            drag.failed, drag.think = True, str(e)
            with suppress(Exception):
                driver.mouse_event("up", *hand)
            return f"按看到的滑「{look}」失败：{e}"
        self._touch()
        self._settled(driver, seen)
        how = ("认出是整张图在转，按图上线条算出四个摆正的方向，挑最像" if by_turn is not None
               else f"从头滑到尾看了 {len(keep)} 种样子，挑最像")
        return (f"按看到的滑「{look}」：{how}「{want}」的再细看一遍，"
                f"停在滑轨 {round(spot * 100)}% 处松手"
                + new_texts(seen, getattr(self, "_after", {}), getattr(self, "_flashes", {})))

    def _by_turn(self, step: Step, first: np.ndarray, turning: tuple, top: float, want: str,
                 go: Callable[..., np.ndarray]) -> tuple[float, bool | None, np.ndarray, np.ndarray] | None:
        """滑块转的是一整张图：四个线条横平竖直的方向画成大图让模型挑，按「滑一格转几度」算出位置滑过去，
        差几度再补一下，放大看一眼对不对；不对就换一张再挑。
        回 (位置, 看对没有, 现在那块, 挑中的那张)；挑不出回 None（照老办法一张张挑）。"""
        per, area = turning
        small = turn.square(first, area)
        turns = [t for t in turn.upright(small) if turn.place(t, per, top) is not None]
        if len(turns) < 2:
            return None
        shown = [turn.shown(first, area, t, TURN_SIDE) for t in turns]
        skip: list[int] = []
        while len(skip) < len(turns):
            i = self._pick(step, shown, want, skip or None)
            if i is None or i + 1 in skip:
                return None
            spot = turn.place(turns[i], per, top)
            if spot is None:
                return None
            aim = turn.rotate(small, turns[i])
            crop = go(spot)
            deg, _, _ = turn.turned(aim, turn.square(crop, area))
            off = (deg + 180) % 360 - 180  # 现在的比挑中的还多转了几度
            if abs(off) > TURN_OFF:
                spot = min(max(spot - off / per, 0.0), top)
                crop = go(spot)
            checked = self._looks_right(step, crop, want)
            if checked is not False:
                return spot, checked, crop, crop
            skip.append(i + 1)
        return None

    @staticmethod
    def _track_end(go: Callable[..., np.ndarray], geo, sx: float, ex: float) -> float:
        """滑轨实际到哪为止（按认出的终点算 1）：认的终点只是估计。滑到那里画面还在变，就每次多走 END_STEP
        往外试，到画面不再变（滑块顶到头了）；再在「还在变」和「不变了」之间对半找几次，找出顶到头的那一点。
        往外试时画面上的手停在最后一次画面还在变的地方，不画到滑轨外面去。"""
        def inside(p: float) -> bool:  # 手别滑出窗口
            x = sx + (ex - sx) * p
            return geo.x <= x <= geo.x + geo.width
        lo, hi = 0.0, 1.0
        last = go(hi)
        while True:
            further = hi + END_STEP
            if further > END_MAX or not inside(further):
                return hi
            nxt = go(further, show=hi)
            if _diff(nxt, last) < NO_CHANGE:  # 再往外画面不变：到 hi 时已经顶到头，头在上一步和 hi 之间
                stuck, lo, top = last, max(lo, hi - END_STEP), hi
                break
            lo, hi, last = hi, further, nxt
        for _ in range(END_BISECT):  # 头在 lo（还在变）和 top（不变了）之间
            mid = (lo + top) / 2
            if _diff(go(mid), stuck) < NO_CHANGE:
                top = mid
            else:
                lo = mid
        return top

    def _pick(self, step: Step, crops: list[np.ndarray], want: str, skip: list[int] | None = None) -> int | None:
        """几张截图拼成一张交给看图的模型挑最像 want 的；回下标（0 开始）。skip：不再挑的（编号，1 开始）。"""
        import cv2
        ok, png = cv2.imencode(".png", sweep.sheet(crops, guides=True))
        if not ok or self.pick_frame is None:
            return None
        self._doing(step, "重新挑哪一张对" if skip else f"在 {len(crops)} 张里挑哪一张对")
        try:
            got = self.pick_frame(png.tobytes(), want, len(crops), skip) if skip else \
                self.pick_frame(png.tobytes(), want, len(crops))
        finally:
            self._doing(step, "")
        return None if got is None else got - 1

    def _looks_right(self, step: Step, crop: np.ndarray, want: str) -> bool | None:
        """调好的这一张放大给看图的模型看：符不符合 want。看不了是 None（照常松手）。"""
        import cv2
        if self.check_frame is None:
            return None
        ok, png = cv2.imencode(".png", sweep.sheet([crop], guides=True, side=CHECK_SIDE, numbered=False))
        if not ok:
            return None
        self._doing(step, "放大看对不对")
        try:
            return self.check_frame(png.tobytes(), want)
        finally:
            self._doing(step, "")

    def _doing(self, step: Step, text: str) -> None:
        """按着滑块等模型时，步骤上写正在想什么（不然看着像停住了）。"""
        with self._lock:
            step.doing = text
            self.version += 1

    def _glide(self, step: Step, screen: Rect, hand: list[float], to: tuple[float, float]) -> None:
        """直播窗里的光标跟着手从 hand 滑到 to。"""
        sx, sy, sw, sh = screen
        with self._lock:
            step.glide = [((hand[0] - sx) / sw, (hand[1] - sy) / sh, 0.0), ((to[0] - sx) / sw, (to[1] - sy) / sh, SEGMENT)]
            self.version += 1


def _diff(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return 255.0
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())


@tool("sweep_look", window=True)
def _do_sweep_look(rt, c: Turn) -> None:
    c.done.append(rt._sweep_look(c.run, c.d, c.driver, c.screen))
