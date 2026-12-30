import math

import numpy as np
import pytest

from cyber_worker.automation import stroke


def test_shapes_expand_to_points_in_the_area():
    rect = stroke.expand("rect", box=[100, 200, 300, 400])
    assert rect[0] == rect[-1] == (100, 200) and (300, 400) in rect
    circle = stroke.expand("ellipse", box=[0, 0, 1000, 1000])
    assert all(abs(math.dist(p, (500, 500)) - 500) < 1e-6 for p in circle) and circle[0] == pytest.approx(circle[-1])
    tri = stroke.expand("polygon", points=[[0, 0], [100, 0], [50, 80]])
    assert tri[-1] == tri[0]  # 多边形自己首尾相接
    assert stroke.place([(500, 500)], (100.0, 50.0, 200.0, 100.0)) == [(200.0, 100.0)]


def test_smooth_passes_every_point_and_bad_args_say_what_to_write():
    pts = [(0.0, 0.0), (100.0, 100.0), (200.0, 0.0)]
    curve = stroke.expand("path", points=[list(p) for p in pts], smooth=True)
    for p in pts:
        assert any(math.dist(p, q) < 1e-6 for q in curve)
    assert len(curve) > len(pts)
    with pytest.raises(stroke.StrokeError, match="box"):
        stroke.expand("ellipse")
    with pytest.raises(stroke.StrokeError, match="两个点"):
        stroke.expand("path", points=[[1, 2]])


def test_resample_spaces_points_evenly_and_timing_follows_length():
    pts = stroke.resample([(0.0, 0.0), (30.0, 0.0)], 3.0)
    assert len(pts) == 11 and pts[-1] == (30.0, 0.0)
    assert stroke.seconds_for([(0.0, 0.0), (900.0, 0.0)]) == pytest.approx(2.0)
    assert stroke.seconds_for([(0.0, 0.0), (1.0, 0.0)]) == stroke.MIN_SECONDS


def test_ink_sees_a_line_drawn_on_the_path_and_changes_elsewhere():
    import cv2

    before = np.full((100, 200, 3), 255, np.uint8)
    path = [(20.0, 50.0), (180.0, 50.0)]
    drawn = before.copy()
    cv2.line(drawn, (20, 50), (180, 50), (0, 0, 0), 2)
    covered, stray = stroke.ink(before, drawn, path)
    assert covered > 0.9 and stray < 0.01
    assert stroke.ink(before, before.copy(), path)[0] == 0  # 没出墨
    popped = drawn.copy()
    popped[:40] = 0  # 弹出了一大块别的东西
    assert stroke.ink(before, popped, path)[1] > stroke.STRAY
