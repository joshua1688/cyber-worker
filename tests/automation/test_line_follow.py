import math
from itertools import pairwise

import cv2
import numpy as np

from cyber_worker.automation import stroke
from cyber_worker.automation.vision import line_follow


def _dashed(img, pts, colour, width, on=20, off=16):
    """沿折线画虚线：on 像素画、off 像素空。"""
    walked, drawing = 0.0, True
    for a, b in pairwise(pts):
        n = max(1, int(math.dist(a, b)))
        for i in range(n):
            p = (a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
            if drawing:
                cv2.circle(img, (round(p[0]), round(p[1])), width // 2, colour, -1)
            walked += 1
            if walked >= (on if drawing else off):
                walked, drawing = 0.0, not drawing


def _near(p, path, d):
    return min(math.dist(p, q) for q in path) <= d


def test_follows_a_dashed_zigzag_instead_of_cutting_across():
    rng = np.random.default_rng(3)
    img = cv2.resize(rng.integers(0, 255, (45, 80, 3)).astype(np.uint8), (800, 450), interpolation=cv2.INTER_NEAREST)
    corners = [(80, 380), (230, 80), (380, 380), (530, 80), (700, 380)]
    cv2.polylines(img, [np.array(corners, np.int32)], False, (20, 20, 20), 18)  # 深色描边连着，虚线在上面
    _dashed(img, corners, (255, 255, 255), 10)
    start, end = (corners[0][0] + 9, corners[0][1] - 7), (corners[-1][0] - 8, corners[-1][1] + 6)  # 点得不准
    path, on = line_follow.follow(img, [start, end])
    route = stroke.resample(path, 4.0)
    line = stroke.resample([tuple(map(float, c)) for c in corners], 4.0)
    assert on > 0.8
    assert all(_near(p, line, 14) for p in route)  # 一路都贴着线
    assert sum(_near(p, route, 14) for p in line) / len(line) > 0.9  # 整条线都描到了（拐角没抄近路）


def test_a_loop_goes_round_both_sides_and_comes_back():
    img = np.full((400, 600, 3), 90, np.uint8)
    cv2.ellipse(img, (300, 200), (200, 130), 0, 0, 360, (255, 255, 255), 6)
    start, across = (500, 200), (100, 200)
    path, _ = line_follow.follow(img, [start, across], close=True)
    route = stroke.resample(path, 4.0)
    assert any(p[1] < 90 for p in route) and any(p[1] > 310 for p in route)  # 上半圈、下半圈都走了
    assert math.dist(route[0], route[-1]) < 12


def test_a_loop_given_only_its_start_dot_finds_its_own_way_round():
    """描一圈，起点终点是同一个色点（模型两个都写「绿点」）：程序自己找圈上最远的一点，整圈都描到。"""
    img = np.full((400, 600, 3), 90, np.uint8)
    cv2.ellipse(img, (300, 200), (200, 130), 0, 0, 360, (255, 255, 255), 6)
    cv2.circle(img, (500, 200), 9, (50, 160, 50), -1)
    path, on = line_follow.follow(img, [(500, 200), (501, 199)], close=True, radii=[9, 9])
    route = stroke.resample(path, 4.0)
    assert on > 0.8
    assert any(p[1] < 90 for p in route) and any(p[1] > 310 for p in route) and any(p[0] < 120 for p in route)
    assert math.dist(route[0], route[-1]) < 12


def test_follow_shape_keeps_waypoints_only():
    assert stroke.expand("follow", points=[[0, 0], [500, 500]], close=True) == [(0.0, 0.0), (500.0, 500.0)]


def test_follows_the_line_that_looks_like_the_start_not_a_shorter_one_nearby():
    """画面上像线的东西很多：从起点那段线认出它的颜色，只沿这一条走；旁边一条别的颜色、更近的线不抄。"""
    img = np.full((400, 700, 3), 70, np.uint8)
    start, end = (80, 300), (620, 300)
    arc = [(80 + 540 * t, 300 - 230 * math.sin(math.pi * t)) for t in np.linspace(0, 1, 120)]
    cv2.line(img, (40, 345), (660, 345), (80, 220, 255), 6)  # 一条一样亮、连贯的黄线，从起点终点下面直通过去
    _dashed(img, [tuple(map(round, p)) for p in arc], (255, 255, 255), 6, on=14, off=12)
    for c, col in ((start, (50, 125, 46)), (end, (47, 47, 211))):
        cv2.circle(img, c, 10, col, -1)
    path, _ = line_follow.follow(img, [start, end], radii=[10, 10])
    route = stroke.resample(path, 4.0)
    assert min(y for _, y in route) < 100  # 沿白色虚线拱上去了，没走下面那条黄线
    assert sum(_near(p, arc, 12) for p in route) / len(route) > 0.9


def test_support_is_low_for_a_route_that_does_not_follow_the_line():
    """找得准不准：沿着线走的路分高；直接连过去（横穿线、走在空处）分低，模型才知道要重新看。"""
    img = np.full((450, 800, 3), 200, np.uint8)
    corners = [(80, 380), (230, 80), (380, 380), (530, 80), (700, 380)]
    cv2.polylines(img, [np.array(corners, np.int32)], False, (20, 20, 20), 18)
    _dashed(img, corners, (255, 255, 255), 10)
    pts = [corners[0], corners[-1]]
    _, seen = line_follow.line_map(img, pts, [9.0, 9.0])
    along = [(round(x), round(y)) for x, y in stroke.resample([tuple(map(float, c)) for c in corners], 1.0)]
    straight = [(round(x), round(y)) for x, y in stroke.resample([(80.0, 380.0), (700.0, 380.0)], 1.0)]
    assert line_follow.support(seen, along) > 0.9
    assert line_follow.support(seen, straight) < 0.5
