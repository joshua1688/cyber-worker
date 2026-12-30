"""The recording switches to a helper's scene page only once the page has drawn its picture (no black frame)."""

import cv2
import numpy as np
import pytest

mac_scene = pytest.importorskip("cyber_worker.automation.io.mac_scene")


def _jpeg(img):
    return cv2.imencode(".jpg", img)[1].tobytes()


def test_a_black_page_with_only_its_input_bar_is_not_ready_yet():
    page = np.zeros((1080, 1920, 3), np.uint8)
    cv2.rectangle(page, (650, 990), (1270, 1060), (40, 40, 40), -1)  # 底栏输入框
    assert not mac_scene.has_picture(_jpeg(page))
    assert not mac_scene.has_picture(None)


def test_a_drawn_desktop_is_ready():
    desk = np.full((1080, 1920, 3), (90, 120, 160), np.uint8)
    assert mac_scene.has_picture(_jpeg(desk))
