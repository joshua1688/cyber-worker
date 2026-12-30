"""换场检测：放大看过的那块，动手后明显变了 → 记录末尾插分界线，前几步的想法不再带着，放大次数重新数。"""

from __future__ import annotations

import numpy as np
from live_fakes import D, FakeDriver, agent_runner, wait_end

from cyber_worker.automation.agent.guards import scene
from cyber_worker.automation.io.base import WindowGeometry


def _question(n: int) -> np.ndarray:
    import cv2
    img = np.full((400, 600, 3), 240, np.uint8)
    if n % 2:  # 每道题图上画的不一样：这题是左上一个大方块
        cv2.rectangle(img, (160, 110), (300, 250), (120, 40, 140), -1)
    else:  # 下一题是右下一个大圆
        cv2.circle(img, (360, 220), 70, (120, 40, 140), -1)
    return img


def test_a_looked_at_block_that_really_changed_counts_but_a_small_highlight_does_not():
    looked: list[scene.Looked] = []
    img = _question(1)
    scene.remember(looked, "题目", img, (150, 100, 450, 300))
    picked = img.copy()
    picked[240:248, 160:180] = 0  # 选中一个选项：只动一小块
    assert scene.moved_on(looked, picked) == []
    assert scene.moved_on(looked, _question(2)) == ["题目"]
    assert scene.moved_on(looked, np.zeros((100, 100, 3), np.uint8)) == []  # 窗口大小变了：不比


class _QuizDriver(FakeDriver):
    """点一下答案就换下一题（题目画在图上，字读不到）。"""

    def __init__(self):
        super().__init__(page=(("e1", "A"), ("e2", "B")))
        self.n = 1

    def geometry(self):
        return WindowGeometry(0.0, 0.0, 600.0, 400.0, scale=1.0, handle=7)

    def capture(self):
        return _question(self.n)

    def click(self, ref):
        self.n += 1
        return super().click(ref)


def test_answering_moves_on_so_the_next_ask_gets_a_boundary_and_no_old_thoughts():
    driver = _QuizDriver()
    r, _, _, asked = agent_runner([D("open", target="做题"), D("zoom", ask="题目和选项", think="九宫格缺右下角，选 A"),
                                   D("click", target="e1", think="选 A"), D("finish", result="做完了")], driver)
    r.locate = lambda png, ask: (0.25, 0.25, 0.75, 0.75)
    r.look = lambda png, ask: "九宫格，问号在右下角"
    r.start("做题")
    wait_end(r)
    last = asked[-1]
    assert any("分界线" in x for x in last["done"])
    assert last["thoughts"] == () and last["zooms"] == 0

