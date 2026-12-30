"""一行字被切成两个框：接回去；名字和头衔、隔着空的两段不接。聊天里不再丢半句话。"""
import cv2
import numpy as np
import pytest

from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.automation.vision.read import read_region
from cyber_worker.automation.vision.text_lines import joined


def box(text, x, y=40, w=100, h=20, score=0.99):
    return TextBox(text, x, y, w, h, score)


def page(w=600, h=300, ground=240):
    return np.full((h, w, 3), ground, np.uint8)


def test_a_line_cut_in_two_is_put_back():
    got = joined(page(), [box("要不要改到周日再去", 185, w=138), box("周六下雨怎么办，", 74, w=120)])
    assert [b.text for b in got] == ["周六下雨怎么办，要不要改到周日再去"] and (got[0].x, got[0].w) == (74, 249)


@pytest.mark.parametrize(("other", "why"), [
    (box("另一段", 190), "隔着空"), (box("下一行", 174, y=62), "不在一行"), (box("大字标题", 172, y=30, h=40), "字号不一样")])
def test_two_separate_pieces_stay_apart(other, why):
    assert len(joined(page(), [box("第一段", 74), other])) == 2, why


def test_a_name_and_its_badge_stay_apart():
    shot = page()
    shot[36:64, 74:174] = (200, 120, 40)  # 头衔有自己的底色
    assert len(joined(shot, [box("管理员", 74), box("小林", 173, w=40)])) == 2


@pytest.mark.parametrize("side", ["left", "right"])
def test_no_half_of_a_message_is_lost(side):
    """气泡里那句被切成两段，离头像远的那半段照样算这条消息的。"""
    shot = page()
    rng = np.random.default_rng(1)
    face_x, bubble = (12, (60, 340)) if side == "left" else (552, (260, 540))
    for y in (30, 130):
        cv2.rectangle(shot, (bubble[0], y), (bubble[1], y + 38), (255, 255, 255), -1)
        shot[y:y + 36, face_x:face_x + 36] = rng.integers(0, 200, (36, 36, 3), np.uint8)
    x = bubble[0] + 12
    boxes = [box(t, x + dx, y=y + 9, w=w) for y in (30, 130) for t, dx, w in (("前半句，", 0, 120), ("后半句", 111, 145))]
    got = read_region(shot, 1.0, (0, 0, 600, 300), lambda img: boxes)
    assert [b.text for b in got] == ["前半句，后半句"] * 2


@pytest.mark.parametrize("side", ["left", "right"])
def test_a_time_label_cut_in_two_keeps_its_day(side):
    """「星期二 22:35」认成了两段：还是一个时间标签，那天是星期几不能丢。"""
    from cyber_worker.automation.agent.timebound import is_label
    shot = page()
    face_x, bubble = (12, (60, 340)) if side == "left" else (552, (260, 540))
    cv2.rectangle(shot, (bubble[0], 80), (bubble[1], 118), (255, 255, 255), -1)
    shot[80:116, face_x:face_x + 36] = np.random.default_rng(1).integers(0, 200, (36, 36, 3), np.uint8)
    boxes = [box("星期二", 262, y=40, w=38), box("22:35", 306, y=40, w=34), box("晚上一起吃饭", bubble[0] + 12, y=89, w=120)]
    got = read_region(shot, 1.0, (0, 0, 600, 300), lambda img: boxes, stamp=is_label)
    assert [b.text for b in got] == ["星期二 22:35", "晚上一起吃饭"] and got[0].kind == "time"
