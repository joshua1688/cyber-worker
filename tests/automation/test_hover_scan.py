"""停上去才弹数的图表：hover 写 look，程序扫一遍收齐。"""
import pytest

from cyber_worker.automation.agent.tools import hover_scan
from cyber_worker.engine.planner.tools import merged

BARS = [30, 90, 50, 70, 20, 80, 60, 40]  # 柱子多高（图高 100）


def _chart(down: bool = False):
    """一张假图：鼠标在哪根柱子身上，就弹出哪根的数。"""
    at = [0.0, 0.0]

    def go(x: float, y: float) -> None:
        at[:] = (y, 100 - x) if down else (x, y)

    def read() -> list[str]:
        i = int(at[0] // 100)
        hit = 0 <= i < len(BARS) and 100 - at[1] <= BARS[i]
        return ["标题", f"{i + 1}月 {BARS[i]} 度"] if hit else ["标题"]
    return go, read


@pytest.mark.parametrize("down", [False, True])
def test_every_bar_is_read_in_order(down):
    go, read = _chart(down)
    got = hover_scan.scan((0, 0, 100, 800) if down else (0, 0, 800, 100), go, read, {"标题"}, lambda: False)
    assert got == [f"{i + 1}月 {v} 度" for i, v in enumerate(BARS)]


def test_a_picture_that_shows_nothing_says_so():
    assert hover_scan.scan((0, 0, 800, 100), lambda x, y: None, lambda: ["标题"], {"标题"}, lambda: False) == []


def test_hover_with_a_picture_becomes_the_scan():
    assert merged.split("hover", {"look": "用电柱状图"}) == ("hover_look", {"look": "用电柱状图"})
    assert merged.split("hover", {"target": "e3"})[0] == "hover"
