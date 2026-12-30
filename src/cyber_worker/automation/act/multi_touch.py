"""多指手势和长按拖动 → 指针动作串：每根手指一串，由 actions.perform_together 按同一条时间线发出去。

坐标用窗口的点；area 是能放手指的区域（设备画面），手指都留在里面。
"""
from __future__ import annotations

import math
import random

from cyber_worker.automation.act import human
from cyber_worker.automation.act.actions import TOUCH, Pause, Point, PointerDown, PointerMove, PointerSequence, PointerUp
from cyber_worker.automation.act.gestures import Rect, tap

STEP = 0.012              # 秒：两次移动之间
STAGGER = 0.025           # 秒：几根手指落下、抬起最多差这么久
MARGIN = 0.03             # 手指离画面边至少这么多（短边的比例）：边上是系统手势
NEAR, FAR = 0.07, 0.42    # 双指离中心最近、最远（短边的比例）
TILT = math.radians(55)   # 双指连线的倾斜：拇指在左下、食指在右上
PINCH_SECONDS = (0.35, 0.55)
TURN_SECONDS = 0.9        # 转 180 度大约这么久
SWIPE_SECONDS = (0.2, 0.3)
FINGER_GAP = 0.16         # 并排几根手指的间隔（短边的比例）
MULTI_SWIPE_LEN = 0.4     # 几指一起划多远（区域高或宽的比例）
PICK_UP = 0.7             # 秒：长按多久东西被拿起来
SETTLE = 0.35             # 秒：拖到了停一下再松手，让它落位


def _ease(u: float) -> float:
    return u * u * (3 - 2 * u)


def _room(center: Point, area: Rect) -> float:
    """中心往四边最多能张开多远，手指还在画面里。"""
    x, y, w, h = area
    edge = MARGIN * min(w, h)
    return max(1.0, min(center[0] - x, x + w - center[0], center[1] - y, y + h - center[1]) - edge)


def _finger(path: list[Point], seconds: float, rng: random.Random) -> PointerSequence:
    """一根手指：落下、停一下、走完 path、停一下、抬起。"""
    seq = PointerSequence(TOUCH, [PointerMove(*path[0]), Pause(rng.uniform(0.0, STAGGER)), PointerDown(),
                                  Pause(human.touch_hold(rng))])
    step = seconds / max(1, len(path) - 1)
    seq.actions += [PointerMove(x, y, step) for x, y in path[1:]]
    seq.actions += [Pause(human.touch_hold(rng)), PointerUp()]
    return seq


def _pair(center: Point, radii: tuple[float, float], angles: tuple[float, float], seconds: float,
          rng: random.Random) -> list[PointerSequence]:
    """中心两边对称的两根手指：离中心的距离和角度从头变到尾。"""
    n = max(2, round(seconds / STEP))

    def path(side: float) -> list[Point]:
        out = []
        for i in range(n + 1):
            u = _ease(i / n)
            r, a = radii[0] + (radii[1] - radii[0]) * u, angles[0] + (angles[1] - angles[0]) * u + side
            out.append((center[0] + r * math.cos(a), center[1] - r * math.sin(a)))
        return out
    return [_finger(path(math.pi), seconds, rng), _finger(path(0.0), seconds, rng)]


def pinch(center: Point, scale: float, area: Rect, rng: random.Random) -> list[PointerSequence]:
    """双指缩放：scale > 1 张开（放大），< 1 捏合（缩小）。画面放不下这么大的倍数就到能到的最大。"""
    short = min(area[2], area[3])
    far = min(FAR * short, _room(center, area))
    near = min(NEAR * short, far / 2)
    times = max(scale, 1 / scale)
    small = max(near, far / times)
    radii = (small, min(far, small * times))
    tilt = TILT + rng.gauss(0.0, 0.08)
    return _pair(center, radii if scale > 1 else radii[::-1], (tilt, tilt), rng.uniform(*PINCH_SECONDS), rng)


def rotate(center: Point, degrees: float, area: Rect, rng: random.Random) -> list[PointerSequence]:
    """双指旋转：degrees 正数顺时针。"""
    r = min(FAR * 0.7 * min(area[2], area[3]), _room(center, area))
    start = TILT + rng.gauss(0.0, 0.08)
    seconds = max(0.35, TURN_SECONDS * abs(degrees) / 180)
    return _pair(center, (r, r), (start, start - math.radians(degrees)), seconds, rng)


def multi_swipe(direction: str, fingers: int, area: Rect, rng: random.Random) -> list[PointerSequence]:
    """几根手指并排往 direction 一起划。"""
    x, y, w, h = area
    dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[direction]
    gap, far = FINGER_GAP * min(w, h), MULTI_SWIPE_LEN * (h if dy else w)
    seconds = rng.uniform(*SWIPE_SECONDS)
    n = max(2, round(seconds / STEP))
    out = []
    for i in range(fingers):
        side = (i - (fingers - 1) / 2) * gap
        sx = x + w / 2 - dx * far / 2 + (side if dy else 0) + rng.gauss(0.0, gap * 0.04)
        sy = y + h / 2 - dy * far / 2 + (side if dx else 0) + rng.gauss(0.0, gap * 0.04)
        out.append(_finger([(sx + dx * far * _ease(k / n), sy + dy * far * _ease(k / n)) for k in range(n + 1)], seconds, rng))
    return out


def hold_drag(start: Point, end: Point, rng: random.Random, hand: human.HandProfile = human.DEFAULT,
              hold: float = PICK_UP) -> PointerSequence:
    """长按拿起来，手指不离开屏幕拖到 end，停一下再松手。"""
    seq = PointerSequence(TOUCH, [PointerMove(*start), PointerDown(), Pause(hold)])
    seq.actions += [PointerMove(px, py, dt) for px, py, dt in human.swipe_path(start, end, rng, hand, hand.thumb)]
    seq.actions += [Pause(SETTLE), PointerUp()]
    return seq


def hold_tap(held: Point, tapped: Point, times: int, rng: random.Random) -> list[PointerSequence]:
    """一根手指按住 held 不放，另一根点 tapped 几下。"""
    lead = 0.25
    other = PointerSequence(TOUCH, [Pause(lead)])
    for _ in range(max(1, times)):
        other.actions += [*tap(tapped, rng).actions, Pause(human.double_gap(rng))]
    total = sum(a.duration for a in other.actions if isinstance(a, Pause | PointerMove))
    return [PointerSequence(TOUCH, [PointerMove(*held), PointerDown(), Pause(total + lead), PointerUp()]), other]
