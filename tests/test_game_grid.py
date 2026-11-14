"""格子对齐多算出来的、棋盘外面的那一行（说明文字、分数栏）要去掉。"""

from types import SimpleNamespace as NS

import numpy as np

from cyber_worker.game.agent import GameAgent


def agent_on(img, box, bg):
    g = object.__new__(GameAgent)
    g.say = lambda *_: None
    g.slow = NS(latest=lambda: (img, 0))
    g.cell, g.box, g.bg = 32, box, bg
    return g


def test_a_row_outside_the_board_is_cut_off():
    img = np.full((600, 600, 3), 30, np.uint8)        # 窗口底色：深灰
    img[70:486, 12:588] = (29, 26, 47)                 # 棋盘：深紫，只差一点
    img[200:232, 100:132] = (200, 40, 40)              # 棋盘上一样东西
    g = agent_on(img, (12, 70, 588, 518), (29, 26, 47))
    g.trim_box()
    assert g.box == (12, 70, 588, 486)
    g.trim_box()                                       # 已经对了：不再动
    assert g.box == (12, 70, 588, 486)


def test_a_board_without_a_plain_background_is_left_alone():
    img = np.random.default_rng(1).integers(0, 255, (600, 600, 3), dtype=np.uint8)   # 背景是图：底色靠不住
    g = agent_on(img, (12, 70, 588, 518), (29, 26, 47))
    g.trim_box()
    assert g.box == (12, 70, 588, 518)
