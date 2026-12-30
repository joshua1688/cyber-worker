"""截图先定宽高：贴着内容、四边留一点、不带进旁边的东西。"""
import numpy as np

from cyber_worker.automation.agent.tools.shot_fit import MARGIN, content_columns, fit_box, pane_columns

H, W = 400, 600


def page():
    img = np.full((H, W, 3), 245, np.uint8)
    img[100:200, 150:350] = np.random.default_rng(1).integers(0, 200, (100, 200, 3))  # 要截的那块
    return img


def test_a_loose_box_shrinks_to_the_content_and_keeps_a_small_margin():
    box = fit_box(page(), (100 / W, 95 / H, 380 / W, 230 / H), 1.0)
    got = [round(v) for v in (box[0] * W, box[1] * H, box[2] * W, box[3] * H)]
    assert got == [150 - MARGIN, 100 - MARGIN, 350 + MARGIN, 200 + MARGIN]


def test_the_margin_stops_before_a_neighbour():
    img = page()
    img[100:200, 353:360] = 0  # 右边隔 3 像素就是别的东西
    img[96:98, 150:350] = 0
    box = fit_box(img, (150 / W, 100 / H, 350 / W, 200 / H), 1.0)
    assert round(box[2] * W) == 353 and round(box[1] * H) == 98


def test_a_picture_with_a_plain_sky_is_not_trimmed():
    img = page()
    img[100:160, 150:350] = (230, 180, 120)  # 照片上半截是一色的天
    box = fit_box(img, (150 / W, 100 / H, 350 / W, 200 / H), 2.0)
    assert round(box[1] * H) == 100 - 2 * MARGIN


def test_columns_follow_what_the_rows_hold_not_the_whole_window():
    img = page()
    img[:, W - 10:] = 120  # 滚动条
    assert content_columns(img[100:200], 1.0, 20) == (150 - MARGIN, 350 + MARGIN)
    assert content_columns(img[:50], 1.0, 20) == (0, W)  # 一片空白：不裁


def test_a_whole_window_or_screen_is_never_trimmed():
    whole = (0.0, 0.0, 1.0, 1.0)
    assert fit_box(page(), whole, 1.0) == whole
    nearly = (2 / W, 3 / H, 1.0, 1.0)  # 照样子框出来的，几乎就是整个窗口
    assert fit_box(page(), nearly, 1.0) == nearly


def small_pane(border=True):
    """一个自己能滚的小框：左右边在 100 和 400，滚动条在 385–396。"""
    img, moved = np.full((H, W, 3), 245, np.uint8), np.zeros((H, W), bool)
    img[50:300, 100:401] = 255
    if border:
        img[50:300, 100] = img[50:300, 400] = 200
    img[60:90, 110:200] = img[100:130, 280:370] = 30
    img[50:300, 385:397] = 243
    img[60:120, 386:396] = 120
    moved[60:130, 110:200] = moved[60:130, 280:370] = moved[60:130, 386:396] = True
    return img, moved


def test_a_small_pane_is_measured_to_its_border_without_the_scroll_bar():
    img, moved = small_pane()
    left, right, bar = pane_columns(img, (110, 60, 396, 290), moved, 20, 1.0)
    assert bar and left == 101 and 370 < right <= 386


def test_a_small_pane_without_a_visible_bar_keeps_its_right_side():
    img, moved = small_pane()
    moved[:, 380:] = False
    img[50:300, 385:397] = 255
    assert pane_columns(img, (110, 60, 370, 290), moved, 20, 1.0) == (101, 400, False)
