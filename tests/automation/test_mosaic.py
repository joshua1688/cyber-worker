"""截图打码：字看不出来，照片剩一块平均色，版面还在。"""
import cv2
import numpy as np
import pytest

from cyber_worker.automation.vision import mosaic
from cyber_worker.automation.vision.ocr import TextBox


def test_text_and_photos_are_flattened_and_layout_stays():
    rng = np.random.default_rng(0)
    img = np.full((600, 960, 3), 240, np.uint8)
    img[:, :240] = 200
    img[100:300, 400:600] = rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)
    img[400:420, 300:420:4] = 0
    out = mosaic.cover(img, [TextBox("字", 300, 400, 120, 20, 1.0)])
    assert out.shape == img.shape
    assert out[120:280, 420:580].std(axis=(0, 1)).max() < 6  # 只剩一片平均色
    assert out[402:418, 304:416].std(axis=1).max() < 1  # 每一行都是一个颜色：只剩横条，看不出笔画
    assert abs(int(out[550, 100, 0]) - 200) < 3 and abs(int(out[550, 800, 0]) - 240) < 3


def test_small_avatars_go_but_plain_icons_stay():
    img = np.full((600, 1280, 3), 30, np.uint8)
    img[100:120, 100:120] = (90, 40, 20)   # 小头像：带颜色
    img[100:120:3, 100:120] = (30, 90, 160)
    cv2.circle(img, (505, 105), 7, (200, 200, 200), 1)  # 灰色图标
    out = mosaic.cover(img)
    assert out[102:118, 102:118].std(axis=(0, 1)).max() < 12
    assert (out[95:115, 495:515] == img[95:115, 495:515]).all()


def test_words_missed_the_first_time_are_masked_and_leftovers_refuse():
    img = np.full((600, 960, 3), 240, np.uint8)
    looks = iter([[], [], [TextBox("漏", 200, 200, 80, 40, .9)], [], []])  # 每遍查两次：原样一次、拉开明暗一次
    out = mosaic.redact(img, lambda _: next(looks))
    assert (out[108:112, 110:130] != 240).any()   # 放大一倍认到的，位置换回原图
    with pytest.raises(mosaic.NotClean):
        mosaic.redact(img, lambda _: [TextBox("还在", 10, 10, 50, 20, .9)])


def test_common_button_words_stay_unless_something_masked_overlaps():
    img = np.full((600, 960, 3), 240, np.uint8)
    img[100:120, 100:140:4] = img[300:320, 100:140:4] = 0
    back, word = TextBox("返回", 100, 100, 40, 20, .9), TextBox("张三", 100, 300, 40, 20, .9)
    out = mosaic.redact(img, lambda x: [back, word] if x.shape == img.shape else [], lambda t: t == "返回")
    assert (out[100:120, 100:140] == img[100:120, 100:140]).all()
    assert (out[302:318, 104:136] != img[302:318, 104:136]).any()
    over = TextBox("张三", 110, 105, 40, 20, .9)
    out = mosaic.redact(img, lambda x: [back, over] if x.shape == img.shape else [], lambda t: t == "返回")
    assert (out[100:120, 100:140] != img[100:120, 100:140]).any()


def test_a_whole_area_taken_for_a_letter_does_not_blank_the_layout():
    img = np.full((600, 400, 3), 40, np.uint8)
    img[200:220, 50:350] = 90  # 一张卡片
    ghost = TextBox("三", 0, 0, 800, 900, .7)
    out = mosaic.redact(img, lambda x: [] if x.shape == img.shape else [ghost])
    assert (out == mosaic.cover(img)).all()
