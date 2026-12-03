"""认自己（self-identification by action contingency）：所有游戏控制器共用。

做法是业界常说的可控性检测：按一下键，跟踪画面上的每样东西，谁的运动因为这一下按键改变了，谁就是「我」。
不看颜色、形状、在画面哪一边，也不管是什么游戏；画面怎么切成一样样东西由调用方给（segment），以后换成共用的感知层。

几条合不合理的检查，不过就当这次没认出来，调用方等一下重试，不带着错的结果往下玩：
- 反应要快：按键后过很久才动的，不是按键动的（多半按的是重开，或者动的是别的东西）。
  多快算快按那样东西自己多久更新一次放宽（一步一步走的游戏一步可能要零点几秒）。
- 反应要是局部的：大多数东西都照按键的方向动了，是整个画面换了（重开、切场景），不是我。
  镜头开始滚、别的东西换了方向走（按键让游戏开跑时常见），方向和按键不一样，不算。
- 反应要持续：只有一帧对得上的不算。
- 按键后才和旁边分开的（站在地上、靠着墙时连成一块）：当它按键前停在分开的地方。
- 按键前就跟不稳的东西（太小、跑得比自己还快、本来就乱动）不拿来判断：看不出按键改没改它。
- 给了方向（按的是方向键、跳键）就要比原来多往那个方向走，而且那几步确实朝那个方向走。
- 两样离得远的东西反应得差不多：分不清，不认（挨着一起动的是同一个我，比如头和身子）。
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import pairwise

Box = tuple[float, float, float, float]  # x, y, w, h（画面像素）

RESPONSE_MAX = 0.5  # 按键后最晚多久（秒）开始动才算按键动的；这样东西本来更新得慢就按它的两步算
MIN_PX = 3.0  # 偏离原来的运动至少这么多像素才算动了
MIN_SHARE = 0.15  # 或者它自己短边的这么多（东西大时要动得多一点才算）
SIDE_MAX = 0.5  # 给了方向时，每一步侧向走的不超过沿方向走的这么多
GLOBAL_SHARE = 0.5  # 按键后这么多东西都变了：整个画面换了
GLOBAL_MIN = 3  # 至少这么多样东西一起变才算整个画面换了（画面上只有两三样东西时不算）
TIE = 0.8  # 第二名的反应有第一名的这么多：分不清
MAX_AGE = 0.25  # 一样东西这么久（秒）没看到就算跟丢了
MIN_HISTORY = 3  # 按键前至少跟到这么多帧，才知道它本来怎么动
MATCH_REACH = 1.0  # 前后两帧同一样东西：中心挪动不超过它自己大小的这么多倍
MATCH_SIZE = 2.0  # 大小变化不超过这么多倍


@dataclass
class Track:
    """跟踪到的一样东西：(时间, 框, 标签)。"""
    id: int
    path: list[tuple[float, Box, object]] = field(default_factory=list)

    @property
    def box(self) -> Box:
        return self.path[-1][1]


@dataclass
class Response:
    """认出来的「我」：按键那一刻的框和标签、从按键到开始动的时间、按键后一路的框。"""
    box: Box
    tag: object
    latency: float
    path: list[tuple[float, Box]]
    moved: tuple[float, float]  # 偏离原来运动最多的那一下（像素）
    at: float = 0.0  # 按键的时刻（和画面时间同一个钟）
    cell: float = 0.0  # 一跳多远（朝按键方向，前端那条边每次挪的距离的中位数；不是一跳一跳走的就是 0）
    moving: bool = False  # 按键前它自己就在动（不按也会走）


def _centre(b: Box) -> tuple[float, float]:
    return b[0] + b[2] / 2, b[1] + b[3] / 2


def _point(b: Box, direction: tuple[float, float] | None) -> tuple[float, float]:
    """量运动用的点：给了方向就用那一侧的边（长身子的东西，比如蛇，只有前端在动），否则用中心。"""
    cx, cy = _centre(b)
    if direction is None:
        return cx, cy
    dx, dy = direction
    return (b[0] + b[2] if dx > 0 else b[0] if dx < 0 else cx,
            b[1] + b[3] if dy > 0 else b[1] if dy < 0 else cy)


def associate(tracks: list[Track], items: Iterable[tuple[Box, object]], t: float, next_id: int) -> int:
    """把这一帧的东西接到已有的跟踪上（贪心最近邻，像 SORT 那样只按位置和大小），接不上的另开一条。返回下一个编号。"""
    items = list(items)
    pairs = []
    for i, (b, tag) in enumerate(items):
        cx, cy = _centre(b)
        for k, tr in enumerate(tracks):
            if t - tr.path[-1][0] > MAX_AGE:  # 跟丢太久的不再接（附近冒出来的别的东西会被接成一条假的轨迹）
                continue
            pb = tr.box
            px, py = _centre(pb)
            size = max(pb[2], pb[3], b[2], b[3], 1.0)
            # 宽、高分别比（只比面积的话，跳走以后地上一条又宽又扁的线会被接成同一样东西）
            rw = max(b[2], 1.0) / max(pb[2], 1.0)
            rh = max(b[3], 1.0) / max(pb[3], 1.0)
            d = math.hypot(cx - px, cy - py)
            # 外观一样（同一个标签，比如同一种颜色）又挨着的：形状变得再多也是同一样东西（拐弯的长身子，横条变竖条）
            same_look = tag is not None and tag == tr.path[-1][2] and _touch(b, pb)
            if same_look or (d <= MATCH_REACH * size and all(1 / MATCH_SIZE <= r <= MATCH_SIZE for r in (rw, rh))):
                pairs.append((d / size, i, k))
    used_i: set[int] = set()
    used_k: set[int] = set()
    for _, i, k in sorted(pairs):
        if i in used_i or k in used_k:
            continue
        used_i.add(i)
        used_k.add(k)
        tracks[k].path.append((t, items[i][0], items[i][1]))
    for i, (b, tag) in enumerate(items):
        if i not in used_i:
            tracks.append(Track(next_id, [(t, b, tag)]))
            next_id += 1
    return next_id


def _inside(p: tuple[float, float], b: Box) -> bool:
    return b[0] <= p[0] <= b[0] + b[2] and b[1] <= p[1] <= b[1] + b[3]


def split_off(tracks: list[Track], pressed_at: float) -> None:
    """按键后才分出来的一块（按键前它和旁边的东西连成一块，比如站在地上、靠着墙）：
    刚出现的位置在按键前某一块里面，就当它按键前一直停在出现的那个位置，补上按键前的轨迹。"""
    olds = [tr for tr in tracks if tr.path[0][0] <= pressed_at]
    for tr in tracks:
        t1, b1, tag = tr.path[0]
        if t1 <= pressed_at or t1 - pressed_at > RESPONSE_MAX:
            continue
        c = _centre(b1)
        parent = next((o for o in olds if _inside(c, _last_before(o, pressed_at))), None)
        if parent is not None:
            tr.path[:0] = [(t, b1, tag) for t, _, _ in parent.path if t <= pressed_at]


def _last_before(tr: Track, pressed_at: float) -> Box:
    return [b for t, b, _ in tr.path if t <= pressed_at][-1]


def deviation(tr: Track, pressed_at: float, direction):
    """这样东西按键前的运动接着往后推，按键后偏离了多少：[(时间, 沿方向, 侧向, 总偏离)]，和按键时的样子。"""
    before = [(t, b, tag) for t, b, tag in tr.path if t <= pressed_at]
    after = [(t, b) for t, b, _ in tr.path if t > pressed_at]
    if len(before) < MIN_HISTORY or not after:  # 按键前没跟够几帧：不知道它本来怎么动
        return None
    t0, b0, tag = before[-1]
    p0 = _point(b0, direction)
    vx = vy = 0.0
    if len(before) >= 2:
        ts, bs, _ = before[0]
        ps = _point(bs, direction)
        if t0 > ts:
            vx, vy = (p0[0] - ps[0]) / (t0 - ts), (p0[1] - ps[1]) / (t0 - ts)
    need = max(MIN_PX, MIN_SHARE * min(b0[2], b0[3]))
    # 一格一格跳着走的东西（贪吃蛇、俄罗斯方块、走格子）：按匀速推，最多差一跳。量出按键前最大的一跳（量化步长），
    # 推算时放宽这么多；朝按键方向的那一份，判断按键效果时也扣掉（本来就有的一跳不算按键起的作用）
    pts = [_point(b, direction) for _, b, _ in before]
    jump = max((math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in pairwise(pts)), default=0.0)
    if direction is None:
        jump_along = jump
    else:
        n = math.hypot(*direction) or 1.0
        jump_along = max((abs((q[0] - p[0]) * direction[0] + (q[1] - p[1]) * direction[1]) / n for p, q in pairwise(pts)),
                         default=0.0)
    for t, b, _ in before[1:-1]:  # 按键前按匀速推都推不准（跟错了、本来就乱动）：看不出按键改没改它
        p = _point(b, direction)
        if math.hypot(p[0] - (p0[0] + vx * (t - t0)), p[1] - (p0[1] + vy * (t - t0))) >= need + jump:
            return None
    out, last = [], p0
    for t, b in after:
        p = _point(b, direction)
        ex, ey = p[0] - (p0[0] + vx * (t - t0)), p[1] - (p0[1] + vy * (t - t0))
        sx, sy = p[0] - last[0], p[1] - last[1]  # 这一步实际往哪走
        last = p
        if direction is None:
            along, fits = math.hypot(ex, ey), True
        else:
            dx, dy = direction
            n = math.hypot(dx, dy) or 1.0
            along = (ex * dx + ey * dy) / n  # 比本来的运动多往这个方向走了多少：按键起的作用
            step_along, step_side = (sx * dx + sy * dy) / n, abs(sx * dy - sy * dx) / n
            fits = step_along > 0 and step_side <= SIDE_MAX * step_along  # 这一步确实朝按的方向走（拐弯时不算原来那个方向停下的量）
        out.append((t, along - jump_along, fits, math.hypot(ex, ey), b))
    return out, b0, tag


def _touch(a: Box, b: Box) -> bool:
    """两个框挨着或重叠（留一点缝：分块时边上差一两个像素）。"""
    gap = max(MIN_PX, 0.25 * min(a[2], a[3], b[2], b[3]))
    return (a[0] - gap <= b[0] + b[2] and b[0] - gap <= a[0] + a[2]
            and a[1] - gap <= b[1] + b[3] and b[1] - gap <= a[1] + a[3])


def _step(tr: Track) -> float:
    """这样东西自己多久更新一次（相邻两次位置真的变了的间隔，中位数）。"""
    at = [t1 for (_, b0, _), (t1, b1, _) in pairwise(tr.path) if b0 != b1]  # 每次真的挪了的时刻
    gaps = sorted(b - a for a, b in pairwise(at))
    return gaps[len(gaps) // 2] if gaps else 0.0


def respond(tracks: list[Track], pressed_at: float,
            direction: tuple[float, float] | None = None) -> tuple[Response | None, str]:
    """哪样东西对这一下按键有反应。返回 (认出的「我」, 为什么)；认不出时第一项是 None，第二项说原因。"""
    split_off(tracks, pressed_at)
    hits = []
    for tr in tracks:
        got = deviation(tr, pressed_at, direction)
        if got is None:
            continue
        dev, b0, tag = got
        need = max(MIN_PX, MIN_SHARE * min(b0[2], b0[3]))
        ok = [i for i, (_, along, fits, _, _) in enumerate(dev) if along >= need and fits]
        if not ok:
            continue
        first = ok[0]
        lasting = len(ok) >= 2 or first == len(dev) - 1  # 至少两帧对得上（最后一帧才动的也算，后面没帧了）
        if not lasting:
            continue
        # 反应时间从第一次偏离原来的运动算起：拐弯那一步外框中心会横着跳一下，那一步不算「朝按的方向走」，但已经是反应了
        start = next(i for i, (_, along, _, _, _) in enumerate(dev) if along >= need)
        latency = dev[start][0] - pressed_at
        limit = max(RESPONSE_MAX, 2 * _step(tr))
        best = max(dev[i][1] for i in ok)
        hits.append((best, latency, limit, tr, b0, tag, dev))
    # 大多数东西都照按键的方向动了：整个画面换了。镜头开始滚、东西换了个方向走，和按键方向不一样的不算
    live = sum(1 for tr in tracks if deviation(tr, pressed_at, direction) is not None)
    if len(hits) >= GLOBAL_MIN and len(hits) >= GLOBAL_SHARE * max(live, 1):
        return None, f"按键后画面上 {len(hits)} / {live} 样东西都照按的方向动了：整个画面换了（重开、切场景），不是我在动"
    if not hits:
        return None, "按键后没有哪样东西跟着动"
    hits.sort(key=lambda h: h[0], reverse=True)
    best, latency, limit, tr, b0, tag, dev = hits[0]
    if latency > limit:
        return None, f"跟着动的那样东西过了 {latency * 1000:.0f} 毫秒才动，太晚，不是按键动的"
    alike = [h for h in hits[1:] if h[0] >= TIE * best and h[1] <= h[2]]
    if alike:
        if not all(_touch(h[4], b0) for h in alike):
            return None, "有两样东西对按键的反应差不多，分不清哪个是我"
        # 挨在一起、一起动的是同一个我（头和身子）：取先动的，一样早取小的（头）
        group = [hits[0], *alike]
        best, latency, limit, tr, b0, tag, dev = min(group, key=lambda h: (round(h[1], 2), h[4][2] * h[4][3]))
    peak = max(dev, key=lambda d: d[1])
    p0 = _point(b0, direction)
    p1 = _point(peak[4], direction)
    path = [(t, b) for t, b, _ in tr.path if t > pressed_at]
    edge = [_point(b, direction) for b in [b0, *(b for _, b in path)]]
    jumps = sorted(d for p, q in pairwise(edge) if (d := math.hypot(q[0] - p[0], q[1] - p[1])) >= MIN_PX)
    cell = jumps[len(jumps) // 2] if jumps else 0.0
    moving = len({b for t, b, _ in tr.path if t <= pressed_at}) > 1
    return Response(b0, tag, latency, path, (p1[0] - p0[0], p1[1] - p0[1]), pressed_at, cell, moving), "认出来了"


def record(grab: Callable[[], tuple[object, float]], press: Callable[[], object],
           segment: Callable[[object], Iterable[tuple[Box, object]]],
           before: float = 0.3, after: float = 1.0,
           release: Callable[[], object] | None = None,
           on_frame: Callable[[object, float], object] | None = None) -> tuple[list[Track], float] | None:
    """按一下键，录下前后每样东西的轨迹：先看 before 秒，按键（press），再看 after 秒，最后松开（release，按住时用）。
    on_frame(画面, 时间)：每一帧也交给它（看画面变化用）。返回 (轨迹, 按键时刻)；键没按成返回 None。"""
    tracks: list[Track] = []
    next_id, seen = 0, None

    def watch(seconds: float) -> None:
        nonlocal next_id, seen
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            f, t = grab()
            if f is None or t == seen:
                continue
            seen = t
            next_id = associate(tracks, segment(f), t, next_id)
            if on_frame is not None:
                on_frame(f, t)

    watch(before)
    pressed_at = time.monotonic()
    if press() is False:
        return None
    try:
        watch(after)
    finally:
        if release is not None:
            release()
    return tracks, pressed_at


def live_before(tracks: list[Track], pressed_at: float) -> bool:
    """按键前画面在不在动（有新的画面进来）：停在结束画面、暂停时不动，这时按键的结果不算数。"""
    return len({t for tr in tracks for t, _, _ in tr.path if t <= pressed_at}) >= MIN_HISTORY


def probe(grab: Callable[[], tuple[object, float]], press: Callable[[], object],
          segment: Callable[[object], Iterable[tuple[Box, object]]],
          direction: tuple[float, float] | None = None,
          before: float = 0.3, after: float = 1.0, dump: str | None = None) -> tuple[Response | None, str]:
    """按一下键认自己：先看 before 秒（量出每样东西本来怎么动），按键，再看 after 秒。
    grab() → (画面, 时间)，画面是 None 时跳过；press() 按键（返回 False 当没按成）；
    segment(画面) → [(框, 标签)]；direction = 按键该让我往哪动（屏幕坐标，向上是 (0, -1)），不知道就 None。
    dump：认不出时把每条轨迹写到这个文件（调试用）。"""
    got_tracks = record(grab, press, segment, before, after)
    if got_tracks is None:
        return None, "键没按成"
    tracks, pressed_at = got_tracks
    got, why = respond(tracks, pressed_at, direction)
    if got is None and dump:
        import json
        with open(dump, "w") as fh:
            json.dump({"why": why, "pressed_at": pressed_at,
                       "tracks": [[(t, list(b)) for t, b, _ in tr.path] for tr in tracks]}, fh)
    return got, why
