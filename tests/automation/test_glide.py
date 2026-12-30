"""光标路线：没有尖角、不出界、经过目标、快慢合理（规则见 automation/glide.py）。"""

import math
import random
import time

import numpy as np
import pytest

from cyber_worker.automation import glide
from cyber_worker.automation.glide import Glider, plan

BOUNDS = (0.0, 0.0, 880.0, 520.0)


def tightest(pts: np.ndarray) -> float:
    """最急处的转弯半径（相邻三点的外接圆）。"""
    a, b, c = pts[:-2], pts[1:-1], pts[2:]
    ab, bc, ac = (np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(c - a, axis=1))
    area = np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]))
    ok = area > 1e-9
    return float((ab[ok] * bc[ok] * ac[ok] / (2 * area[ok])).min()) if ok.any() else math.inf


def walk(seed: int, n: int = 25):
    """随机走：方向随机、长短随机（50…700 点），离边有距离、彼此不太挤。"""
    rng = random.Random(seed)
    pts = [(rng.uniform(200, 680), rng.uniform(120, 400))]
    while len(pts) < n:
        a, d = rng.uniform(0, math.tau), 50 * 14 ** rng.random()
        q = (pts[-1][0] + math.cos(a) * d, pts[-1][1] + math.sin(a) * d)
        if 44 < q[0] < 836 and 36 < q[1] < 484 and all(math.dist(q, r) > 36 for r in pts):
            pts.append(q)
    return pts


@pytest.mark.parametrize("look", [False, True])
def test_random_routes_have_no_sharp_turn_and_stay_inside(look):
    worst, hops = math.inf, 0  # 最急处 / 这段该有的最小半径
    for seed in range(3):
        pts = walk(seed)
        g = Glider(BOUNDS)
        g.pos = pts[0]
        for i in range(1, len(pts)):
            route = g.to(pts[i], pts[i + 1] if look and i + 1 < len(pts) else None)
            assert route.points[0] == pytest.approx(pts[i - 1])
            assert route.points[-1] == pytest.approx(pts[i])
            assert (route.points[:, 0] >= 0).all() and (route.points[:, 0] <= BOUNDS[2]).all()
            assert (route.points[:, 1] >= 0).all() and (route.points[:, 1] <= BOUNDS[3]).all()
            worst = min(worst, tightest(route.points) / glide.radius_for(math.dist(pts[i - 1], pts[i])))
            hops += 1
    assert hops == 72
    assert worst > 0.8  # 取点误差内都不比这段的最小转弯半径急


def test_departs_along_the_arrival_heading():
    """从一个点出发时沿用游过来的方向：不原地拧头。"""
    g = Glider(BOUNDS)
    g.pos = (100, 260)
    first = g.to((500, 260))
    second = g.to((450, 300))  # 下一个点在身后：要掉头
    d = second.points[3] - second.points[0]
    start = math.atan2(d[1], d[0])
    assert abs(math.remainder(start - first.heading, math.tau)) < 0.15
    assert tightest(second.points) > glide.radius_for(math.dist((500, 260), (450, 300))) * 0.8


def test_timing_slow_near_fast_far_and_slower_in_bends():
    near = plan((300, 260), 0.0, (360, 260), BOUNDS)
    far = plan((60, 260), 0.0, (820, 260), BOUNDS)
    assert 0.4 < near.duration < 1.3
    assert 1.5 < far.duration < 3.5
    assert far.duration / 760 < near.duration / 60  # 平均起来远的快
    assert (np.diff(far.times) > 0).all()
    speed = np.linalg.norm(np.diff(far.points, axis=0), axis=1) / np.diff(far.times)
    assert speed.max() <= glide.V_MAX * 1.05


def test_same_point_is_no_move():
    g = plan((10, 10), None, (10.5, 10), BOUNDS)
    assert g.duration == 0


def test_keyframes_and_scale():
    g = plan((100, 100), None, (600, 400), BOUNDS)
    keys = g.keyframes(10)
    assert len(keys) == 11 and keys[0][2] == 0 and keys[-1][2] == pytest.approx(g.duration)
    assert keys[-1][:2] == pytest.approx((600, 400))
    assert g.scaled(1.0).duration == pytest.approx(1.0)


def test_fast_enough_to_plan_one_hop():
    t0 = time.perf_counter()
    g = Glider(BOUNDS)
    g.pos = (100, 100)
    for q in [(700, 400), (650, 430), (120, 80)]:
        g.to(q, (400, 260))
    assert (time.perf_counter() - t0) / 3 < 0.5


def test_short_hops_turn_small_long_hops_turn_wide():
    """弯和距离成比例：近处掉头兜小圈，不在两张牌之间兜一个比整手牌还大的圈。"""
    assert glide.radius_for(30) == pytest.approx(12)
    assert glide.radius_for(500) == glide.R_MIN and glide.radius_for(5) == glide.R_FLOOR
    g = Glider(BOUNDS)
    g.pos = (300, 300)
    g.to((330, 300))  # 往右挪一张牌
    back = g.to((300, 300))  # 再回到左边那张：要掉头
    span = back.points.max(0) - back.points.min(0)
    assert span.max() < 70  # 圈的大小跟两张牌的距离差不多，不是 70 多点宽
    assert tightest(back.points) > glide.radius_for(30) * 0.8
