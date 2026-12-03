"""转图认法（flow/vision/turn）：整张图在转才认、滑一格转几度、四个摆正方向、滑到哪。"""

import cv2
import numpy as np

from cyber_worker.flow.vision import sweep, turn


def _pic() -> np.ndarray:
    pic = np.full((120, 120, 3), 230, np.uint8)
    cv2.rectangle(pic, (35, 20), (85, 100), (40, 40, 160), -1)
    cv2.circle(pic, (60, 22), 14, (20, 160, 20), -1)
    cv2.line(pic, (10, 110), (110, 110), (0, 0, 0), 3)
    return pic


def _page(angle: float, inner: float | None = None) -> np.ndarray:
    img = np.full((160, 200, 3), 230, np.uint8)
    p = turn.rotate(_pic(), angle)
    if inner is not None:  # 里圈反着转
        mask = np.zeros((120, 120), np.uint8)
        cv2.circle(mask, (60, 60), 32, 1, -1)
        p[mask.astype(bool)] = turn.rotate(_pic(), inner)[mask.astype(bool)]
    img[20:140, 40:160] = p
    return img


def test_a_whole_picture_turning_is_recognised_with_its_rate_and_direction():
    spots = sweep.coarse(1.0)
    for per in (360.0, -300.0):
        got = turn.rate([_page(70 + per * p) for p in spots], spots)
        assert got is not None and abs(got[0] - per) < 10, (per, got)


def test_inner_and_outer_rings_turning_apart_is_not_a_whole_picture_turning():
    spots = sweep.coarse(1.0)
    assert turn.rate([_page(70 + 360 * p, inner=70 - 360 * p) for p in spots], spots) is None


def test_a_big_outer_ring_turning_against_a_small_inner_disc_is_not_a_whole_picture_turning():
    """外圈（带着方形画布的四个角）占的地方比里圈大得多：整块比的差被外圈拉低，分圈看才认得出不是整张在转。"""
    def page(a: float) -> np.ndarray:
        img = np.full((260, 260, 3), 245, np.uint8)
        outer = turn.rotate(cv2.resize(_pic(), (180, 180)), -a)
        inner = turn.rotate(cv2.resize(_pic(), (180, 180)), a)
        disc = np.zeros((180, 180), np.uint8)
        cv2.circle(disc, (90, 90), 50, 1, -1)
        outer[disc.astype(bool)] = inner[disc.astype(bool)]
        img[40:220, 40:220] = outer
        return img
    spots = sweep.coarse(1.0)
    assert turn.rate([page(70 - 180 * p) for p in spots], spots) is None


def test_one_of_the_four_upright_turns_puts_the_picture_back_and_place_finds_it_on_the_track():
    spots = sweep.coarse(1.0)
    crops = [_page(70 + 360 * p) for p in spots]
    per, area = turn.rate(crops, spots)
    turns = turn.upright(turn.square(crops[0], area))
    assert any(abs(((70 + t + 180) % 360) - 180) <= 3 for t in turns), turns
    assert turn.place(290, per, 1.0) is not None and abs(turn.place(290, per, 1.0) - 290 / 360) < 0.03
    assert turn.place(90, 90.0, 0.5) is None  # 整条滑轨只转 45°，够不着 90°
