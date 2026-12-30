"""分栏线：面板的边是一条连着的线；对齐的几张图、几个气泡的边连起来再长也不是。"""

import numpy as np

from cyber_worker.automation.vision.panes import separators

H, W = 600, 700


def chat(*pictures: tuple[int, int]) -> np.ndarray:
    """右边头像那一列左侧，几张右边对齐的图（上边、下边）。"""
    im = np.full((H, W, 3), 34, np.uint8)
    rng = np.random.default_rng(1)
    for a, b in pictures:
        im[a:b, 300:600] = rng.integers(90, 200, (b - a, 300, 3), np.uint8)
    return im


def test_pictures_lined_up_on_the_right_are_not_a_pane_border():
    im = chat((0, 180), (210, 400), (430, 590))  # 占了九成的行，可中间断开
    assert separators(im, 1.0) == []


def test_a_thin_line_and_a_change_of_ground_are_borders():
    im = chat((40, 180), (210, 400), (430, 590))
    im[40:, 200] = 60  # 细线：标题栏那一截没有
    assert separators(im, 1.0) == [200]
    im = chat((40, 180))
    im[:, :200] = 47  # 两块底色
    im[300:360, :200] = 34  # 选中的一行和右边一个颜色：断了也是分栏
    assert separators(im, 1.0) == [200]
