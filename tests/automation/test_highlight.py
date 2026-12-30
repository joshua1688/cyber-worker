"""照底色认一排格子里选中的那个。"""
import numpy as np

from cyber_worker.automation.vision.highlight import highlighted

BLUE, WHITE = (60, 150, 250), (255, 255, 255)


def row(colours, w=50, h=40, k=2):
    shot = np.zeros((h * k, w * k * len(colours), 3), np.uint8)
    for i, c in enumerate(colours):
        shot[:, i * w * k:(i + 1) * w * k] = c
        shot[30:50, i * w * k + 20:i * w * k + 60] = (20, 20, 20)       # 格子里的字
    return [(100 + i * w, 200, w, h) for i in range(len(colours))], shot


def test_the_only_cell_with_another_ground_is_the_selected_one():
    rects, shot = row([BLUE, WHITE, BLUE, BLUE, BLUE])
    assert highlighted(rects, shot, (100, 200), 2) == {1}


def test_nothing_is_guessed_when_the_row_does_not_say():
    for colours in ([BLUE] * 5, [BLUE, BLUE, WHITE],                      # 都一样；只有三个（多半是主按钮）
                    [BLUE, WHITE, BLUE, WHITE, BLUE],                     # 两个不一样
                    [(200, 30, 30), (20, 200, 40), (30, 30, 200), (250, 250, 90), WHITE]):   # 一排图片
        rects, shot = row(colours)
        assert highlighted(rects, shot, (100, 200), 2) == set()


def test_a_cell_read_as_two_lines_is_one_column_and_uneven_rows_are_left_alone():
    rects, shot = row([BLUE, WHITE, BLUE, BLUE, BLUE])
    two = [(x + dx, y, 30 if y == 202 else 20, 12) for x, _, _, _ in rects for y, dx in ((202, 10), (222, 15))]
    two[2] = (150, 200, 50, 40)                                           # 选中那格框得住，别的只认出字
    assert highlighted(two[:3] + two[4:], shot, (100, 200), 2) == {2}
    uneven = [(100, 200, 30, 40), (150, 200, 50, 40), (270, 200, 20, 40), (300, 200, 20, 40), (345, 200, 5, 40)]
    assert highlighted(uneven, shot, (100, 200), 2) == set()              # 一行里的时间、标签、价格：不等距
