"""HUD 解析：游戏区框大了一圈、盖住了分数那一行，也照样认出分数。"""

from types import SimpleNamespace as NS

import numpy as np

from cyber_worker.game.hud import HudReader


class FakeOcr:
    def __init__(self, boxes):
        self.boxes = boxes

    def read(self, rgb):
        return self.boxes


def test_labelled_numbers_inside_the_play_area_still_count():
    boxes = [NS(text="得分 7 最高 43 第 2 局", x=10, y=45, w=300, h=16),   # 顶上那行：落进了框大了的游戏区
             NS(text="+1", x=200, y=200, w=20, h=16)]                  # 棋盘上飘出来的：不是分数
    h = HudReader(FakeOcr(boxes), skip_box=(6, 38, 594, 503))
    h.locate(np.zeros((520, 600, 3), np.uint8))
    assert h.get("score") == 7 and h.get("best") == 43 and len(h.lines) == 1


def test_a_new_round_forgets_last_rounds_lose_text():
    boxes = [NS(text="输了！按 R 重来。得分 3 最高 43 第 1 局", x=10, y=45, w=300, h=16)]
    h = HudReader(FakeOcr(boxes), skip_box=(6, 38, 594, 503))
    h.locate(np.zeros((520, 600, 3), np.uint8))
    assert any("输了" in ln.text for ln in h.lines)
    h.new_episode()
    assert all(not ln.text and ln.pix is None for ln in h.lines)  # 重新读到以前不拿上一局的字
