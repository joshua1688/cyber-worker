"""拟人化手势 → 指针动作串（flow/act/actions）：点、双击、长按、划、拖，各平台共用。

节奏和轨迹都来自 human.py：落点散开、按住多久、先快后慢带弧度的划动、几下之间的停顿。
平台驱动只负责把动作串发出去，不管这些。
"""
from __future__ import annotations

import random

from cyber_worker.flow.act import human
from cyber_worker.flow.act.actions import (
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
THUMB_ZONE = (0.62, 0.75)  # 往前划（看下面）时起手在区域的这一段：拇指单手握持最顺手的中下部
THUMB_SIDE = 0.06         # 起手点往拇指那一侧偏多少（区域宽的比例）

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
          pointer: str = TOUCH, button: int = LEFT, fling: bool = False) -> PointerSequence:
    """按下、停一下、沿拟人轨迹走到 end、停一下、抬起：手指一路不离开屏幕。拖动也是这个。
    fling：快划，走到 end 时手指还在动、直接抬起（不停），后面的路交给系统的惯性。触屏上弧线朝拇指那一侧弯。"""
    bend = hand.thumb if pointer == TOUCH else None
    seq = PointerSequence(pointer, [PointerMove(*start), PointerDown(button), Pause(human.touch_hold(rng))])
    path = human.flick_path(start, end, rng, hand, bend) if fling else human.swipe_path(start, end, rng, hand, bend)
    seq.actions += [PointerMove(x, y, dt) for x, y, dt in path]
    if not fling:
        seq.actions.append(Pause(human.touch_hold(rng)))
    seq.actions.append(PointerUp(button))
    return seq


def scroll_swipes(direction: str, points: float, area: Rect, rng: random.Random,
                  hand: human.HandProfile = human.DEFAULT, at: Point | None = None,
                  pointer: str = TOUCH, fling: bool = False) -> PointerSequence:
    """让内容往 direction 那边走（往下看 = 手指往上划），area = 能划的区域，at = 从哪附近划。
    fling（刷下一条、翻页、普通往下看）：一下下短快地甩（FLICK_LEN），靠惯性走，大约 points 远就甩几下；
    否则（要精确挪 points 点，读长内容拼图时）：慢慢拖到位、停一下再抬手，太远分几下。
    起手都在拇指顺手的地方：往前划从中下部（THUMB_ZONE）起，往回划从中上部起，往拇指那一侧偏一点。"""
    sign = {"down": -1, "up": 1, "right": -1, "left": 1}.get(direction, 0)  # 手指往哪边走
    seq = PointerSequence(pointer)
    if not sign or points <= 0:
        return seq
    x0, y0, w, h = area
    vertical = direction in ("up", "down")
    span, cross = (h, w) if vertical else (w, h)
    if fling:
        strokes = [span * rng.uniform(*FLICK_LEN) for _ in range(max(1, round(points / (span * FLICK_REACH))))]
    else:
        strokes, left = [], float(points)
        while left > 1:
            strokes.append(min(left, span * STROKE_MAX))
            left -= strokes[-1]
    for d in strokes:
        if seq.actions:
            seq.actions.append(Pause(human.swipe_gap(rng)))
        zone = rng.uniform(*THUMB_ZONE)
        along = zone if sign < 0 else 1 - zone  # 往前划（手指往上 / 往左）从后段起手，往回划从前段起手
        lo, hi = EDGE_KEEP + (d / span if sign < 0 else 0), 1 - EDGE_KEEP - (d / span if sign > 0 else 0)
        along = min(max(along, lo), max(lo, hi))  # 划得长时起手往后挪，终点不到边上
        side = 0.5 + THUMB_SIDE * (hand.thumb if pointer == TOUCH else 0) + rng.gauss(0.0, SIDE_SPREAD)
        if at is not None:
            near = (at[1] - y0) / h if vertical else (at[0] - x0) / w
            along = min(max(near + rng.gauss(0.0, 0.03), lo), max(lo, hi))
            side = ((at[0] - x0) / w if vertical else (at[1] - y0) / h) + rng.gauss(0.0, SIDE_SPREAD / 2)
        a0, c0 = (y0, x0) if vertical else (x0, y0)
        p_along, p_cross = a0 + span * along, c0 + cross * side
        q_along, q_cross = p_along + sign * d, p_cross + rng.gauss(0.0, cross * 0.02)
        start, end = ((p_cross, p_along), (q_cross, q_along)) if vertical else ((p_along, p_cross), (q_along, q_cross))
        seq.actions += swipe(inside(start, area), inside(end, area), rng, hand, pointer, fling=fling).actions
    return seq


def inside(p: Point, area: Rect) -> Point:
    """离区域边留 EDGE_KEEP：不从边上起手。"""
    x0, y0, w, h = area
    return (min(x0 + w * (1 - EDGE_KEEP), max(x0 + w * EDGE_KEEP, p[0])),
            min(y0 + h * (1 - EDGE_KEEP), max(y0 + h * EDGE_KEEP, p[1])))


def _press(rng: random.Random, pointer: str) -> float:
    return human.touch_hold(rng) if pointer == TOUCH else human.press_dwell(rng)
