"""拟人化手势 → 指针动作串（automation/act/actions）：点、双击、长按、划、拖，各平台共用。

节奏和轨迹都来自 human.py：落点散开、按住多久、先快后慢带弧度的划动、几下之间的停顿。
平台驱动只负责把动作串发出去，不管这些。
"""
from __future__ import annotations

import random
from collections.abc import Sequence

from cyber_worker.automation.act import human
from cyber_worker.automation.act.actions import (
    LEFT,
    TOUCH,
    Pause,
    Point,
    PointerDown,
    PointerMove,
    PointerSequence,
    PointerUp,
)

STROKE_MAX = 0.7    # 一下最多划区域高（宽）的这么多，更远分几下
PAGE = 0.6          # 「翻一页」划区域高（宽）的这么多：一下划完
EDGE_KEEP = 0.12    # 起点、终点离区域边至少这么多（比例）：触屏边上是系统的返回、通知栏手势
SIDE_SPREAD = 0.08  # 起点横向（竖着划时）散开多少（区域宽的比例，标准差）
FLICK_LEN = (0.2, 0.35)   # 快划一下划区域高（宽）的这么多
FLICK_REACH = 0.5         # 快划一下（连惯性）大约走区域高（宽）的这么多：要滚更远就多甩几下
RUSH_LEN = (0.5, 0.55)    # 一路甩到头时，每下划区域高（宽）的这么多：划得长、时间一样，甩得更快
THUMB_ZONE = (0.62, 0.75)  # 往前划（看下面）时起手在区域的这一段：拇指单手握持最顺手的中下部
THUMB_SIDE = 0.06         # 起手点往拇指那一侧偏多少（区域宽的比例）

FINGER_START = (0.82, 0.86)   # 没说从哪起手：从离终点那一边的对面起（往上划从下方起手，让开锁屏中下部的图标）
FINGER_LEN = (0.45, 0.55)     # 没说划多远：划区域高（宽）的这么多
START_TRIES = 16               # 起手点落在不该按的东西（输入框、进度条）上就另挑，最多挑这么多次
START_REACH = 0.2              # 挑不到时，起手范围往两头最多放宽区域高（宽）的这么多
BORDER = 0.004                # 指明从屏幕边上起手（拉通知栏、边缘返回）时离边这么多：还在屏幕里

Rect = tuple[float, float, float, float]


def tap(point: Point, rng: random.Random, pointer: str = TOUCH, count: int = 1, button: int = LEFT,
        hold: float | None = None) -> PointerSequence:
    """点一下（count 2 = 双击）。hold：按住多少秒（长按）；不写按拟人的按键时长。"""
    seq = PointerSequence(pointer, [PointerMove(*point)])
    for n in range(max(1, count)):
        if n:
            seq.actions.append(Pause(human.double_gap(rng)))
        seq.actions += [PointerDown(button), Pause(hold if hold is not None else _press(rng, pointer)), PointerUp(button)]
    return seq


def long_press(point: Point, seconds: float, rng: random.Random, pointer: str = TOUCH) -> PointerSequence:
    return tap(point, rng, pointer, hold=seconds)


def swipe(start: Point, end: Point, rng: random.Random, hand: human.HandProfile = human.DEFAULT,
          pointer: str = TOUCH, button: int = LEFT, fling: bool = False,
          seconds: float = human.FLICK_SECONDS) -> PointerSequence:
    """按下、停一下、沿拟人轨迹走到 end、停一下、抬起：手指一路不离开屏幕。拖动也是这个。
    fling：快划，放上去就走，走到 end 时手指还在动、直接抬起（不停），后面的路交给系统的惯性。触屏上弧线朝拇指那一侧弯。"""
    bend = hand.thumb if pointer == TOUCH else None
    hold = human.flick_hold(rng) if fling else human.touch_hold(rng)
    seq = PointerSequence(pointer, [PointerMove(*start), PointerDown(button), Pause(hold)])
    path = human.flick_path(start, end, rng, hand, bend, seconds) if fling else human.swipe_path(start, end, rng, hand, bend)
    seq.actions += [PointerMove(x, y, dt) for x, y, dt in path]
    if not fling:
        seq.actions.append(Pause(human.settle_hold(rng)))
    seq.actions.append(PointerUp(button))
    return seq


def scroll_swipes(direction: str, points: float, area: Rect, rng: random.Random,
                  hand: human.HandProfile = human.DEFAULT, at: Point | None = None,
                  pointer: str = TOUCH, fling: bool = False, avoid: Sequence[Rect] = (),
                  rush: bool = False) -> PointerSequence:
    """让内容往 direction 那边走（往下看 = 手指往上划），area = 能划的区域，at = 从哪附近划，avoid = 里面不能起手的地方。
    fling（刷下一条、翻页、普通往下看）：一下下短快地甩（FLICK_LEN），靠惯性走，大约 points 远就甩几下；
    rush（一路甩到头）：用力甩一下，points 不管；一下接一下地叫，惯性叠起来很快；
    否则（要精确挪 points 点，读长内容拼图时）：慢慢拖到位、停一下再抬手，太远分几下。
    起手都在拇指顺手的地方：往前划从中下部（THUMB_ZONE）起，往回划从中上部起，往拇指那一侧偏一点。"""
    sign = {"down": -1, "up": 1, "right": -1, "left": 1}.get(direction, 0)  # 手指往哪边走
    seq = PointerSequence(pointer)
    if not sign or points <= 0:
        return seq
    x0, y0, w, h = area
    vertical = direction in ("up", "down")
    span, cross = (h, w) if vertical else (w, h)
    if rush:
        strokes = [span * rng.uniform(*RUSH_LEN)]
    elif fling:
        strokes = [span * rng.uniform(*FLICK_LEN) for _ in range(max(1, round(points / (span * FLICK_REACH))))]
    else:
        strokes, left = [], float(points)
        while left > 1:
            strokes.append(min(left, span * STROKE_MAX))
            left -= strokes[-1]
    for d in strokes:
        if seq.actions:
            seq.actions.append(Pause(human.swipe_gap(rng)))
        lo, hi = EDGE_KEEP + (d / span if sign < 0 else 0), 1 - EDGE_KEEP - (d / span if sign > 0 else 0)
        a0, c0 = (y0, x0) if vertical else (x0, y0)
        for n in range(START_TRIES):
            wider = START_REACH * n / START_TRIES
            zone = rng.uniform(THUMB_ZONE[0] - wider, THUMB_ZONE[1] + wider)
            along = zone if sign < 0 else 1 - zone  # 往前划（手指往上 / 往左）从后段起手，往回划从前段起手
            side = 0.5 + THUMB_SIDE * (hand.thumb if pointer == TOUCH else 0) + rng.gauss(0.0, SIDE_SPREAD + wider)
            if at is not None:
                along = ((at[1] - y0) / h if vertical else (at[0] - x0) / w) + rng.gauss(0.0, 0.03 + wider)
                side = ((at[0] - x0) / w if vertical else (at[1] - y0) / h) + rng.gauss(0.0, SIDE_SPREAD / 2)
            along = min(max(along, lo), max(lo, hi))  # 划得长时起手往后挪，终点不到边上
            p_along, p_cross = a0 + span * along, c0 + cross * side
            if not _on_any(inside((p_cross, p_along) if vertical else (p_along, p_cross), area), avoid):
                break
        q_along, q_cross = p_along + sign * d, p_cross + rng.gauss(0.0, cross * 0.02)
        start, end = ((p_cross, p_along), (q_cross, q_along)) if vertical else ((p_along, p_cross), (q_along, q_cross))
        seq.actions += swipe(inside(start, area), inside(end, area), rng, hand, pointer, fling=fling or rush,
                             seconds=human.RUSH_SECONDS if rush else human.FLICK_SECONDS).actions
    return seq


def finger_start(direction: str, area: Rect, start: Point | None = None) -> Point:
    """手指往 direction 划时从哪起手：start 是区域里的比例（0–1），没说就用默认的位置。"""
    x0, y0, w, h = area
    if start is None:
        near = sum(FINGER_START) / 2
        start = {"up": (0.5, near), "down": (0.5, 1 - near), "left": (near, 0.5), "right": (1 - near, 0.5)}[direction]
    fx, fy = (min(1 - BORDER, max(BORDER, v)) for v in start)
    return x0 + w * fx, y0 + h * fy


def finger_swipe(direction: str, area: Rect, rng: random.Random, hand: human.HandProfile = human.DEFAULT,
                 start: Point | None = None, length: float | None = None, pointer: str = TOUCH) -> PointerSequence:
    """手指往 direction 快划一下（方向是手指走的方向，不是内容走的方向）。
    start：从区域的哪里起手（比例），说了就照着，可以在屏幕边上；length：划区域高（宽）的多少。"""
    x0, y0, w, h = area
    dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[direction]
    x, y = finger_start(direction, area, start)
    if start is None:  # 没指定起点：每次散开一点
        x, y = x + rng.gauss(0.0, w * 0.02), y + rng.gauss(0.0, h * 0.01)
    far = length if length is not None else rng.uniform(*FINGER_LEN)
    end = (min(x0 + w * (1 - BORDER), max(x0 + w * BORDER, x + dx * w * far + (rng.gauss(0.0, w * 0.02) if dy else 0))),
           min(y0 + h * (1 - BORDER), max(y0 + h * BORDER, y + dy * h * far + (rng.gauss(0.0, h * 0.01) if dx else 0))))
    return swipe((x, y), end, rng, hand, pointer, fling=True)


def _on_any(p: Point, rects: Sequence[Rect]) -> bool:
    return any(x <= p[0] <= x + w and y <= p[1] <= y + h for x, y, w, h in rects)


def inside(p: Point, area: Rect) -> Point:
    """离区域边留 EDGE_KEEP：不从边上起手。"""
    x0, y0, w, h = area
    return (min(x0 + w * (1 - EDGE_KEEP), max(x0 + w * EDGE_KEEP, p[0])),
            min(y0 + h * (1 - EDGE_KEEP), max(y0 + h * EDGE_KEEP, p[1])))


def _press(rng: random.Random, pointer: str) -> float:
    return human.touch_hold(rng) if pointer == TOUCH else human.press_dwell(rng)
