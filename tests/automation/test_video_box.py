"""页面里的视频在哪一块：画几张页面来认。"""
from __future__ import annotations

import numpy as np
import pytest

from cyber_worker.automation.vision.video_box import fills, find_video, fitted


def page(ground=(20, 20, 24), below=None) -> np.ndarray:
    img = np.zeros((1200, 540, 3), np.uint8)
    img[:] = ground
    if below is not None:
        img[600:] = below
    return img


def picture(h: int, w: int) -> np.ndarray:
    return np.random.default_rng(1).integers(60, 250, (h, w, 3), dtype=np.uint8).repeat(1, axis=0)


def coarse(h: int, w: int) -> np.ndarray:
    """一块一块的颜色，缩小以后还看得出来。"""
    return picture(h // 30 + 1, w // 30 + 1).repeat(30, axis=0).repeat(30, axis=1)[:h, :w]


def test_finds_the_video_between_plain_ground():
    img = page()
    img[300:604] = coarse(304, 540)
    box = find_video(img)
    assert box is not None
    assert box == pytest.approx((0.0, 300 / 1200, 1.0, 304 / 1200), abs=0.004)


def test_a_web_page_with_a_dark_header_and_white_text_below():
    img = page((0, 0, 0))
    img[404:] = 255
    img[100:404] = coarse(304, 540)
    box = find_video(img)
    assert box is not None and box[1] == pytest.approx(100 / 1200, abs=0.004)


def test_text_and_upright_video_are_not_taken_for_it():
    img = page()
    for y in range(300, 620, 40):  # 聊天：左边一行行的字，右边是空的
        img[y:y + 16, 20:400:6] = 230
    assert find_video(img) is None
    assert find_video(coarse(1200, 540)) is None  # 占满整屏的竖视频


def test_two_videos_need_a_tap_to_tell():
    img = page()
    img[100:404] = coarse(304, 540)
    img[700:1004] = coarse(304, 540)
    assert find_video(img) is None
    box = find_video(img, (0.5, 0.7))
    assert box is not None and box[1] == pytest.approx(700 / 1200, abs=0.004)


def test_full_screen_place_and_its_bars():
    assert fitted(1.5, 2.0) == (0.125, 0.0, 0.75, 1.0)
    img = np.zeros((540, 1080, 3), np.uint8)
    img[:, 135:945] = coarse(540, 810)
    assert fills(img, 1.5)
    assert not fills(coarse(540, 1080), 1.5)  # 外面不是底色：换了别的视频
