"""click_look 点完以画面为准：只多出一个小勾也算点上；点了看不出变化的地方不当成「点过了」，下次照常能点。"""
from types import SimpleNamespace as NS

import numpy as np
import pytest


def _driver(screen, clicks, mark: bool, feed: bool | None):
    def click(x, y):
        clicks.append((round(x), round(y)))
        if mark:  # 只在角上画一个小勾（整块平均差很小）
            screen[round(y) - 20:round(y) - 12, round(x) + 12:round(x) + 20] = 255
    extra = {} if feed is None else {"next_change": lambda t: feed, "changed_at": lambda rect: feed}
    return NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=lambda: screen.copy(),
              elements=lambda: [("e1", "确认")], click_at=click, rect=lambda ref: None, **extra)


def _runner():
    from cyber_worker.automation.live import LiveRunner
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.0, 0.0, 1.0, 1.0)
    r.locate_all = lambda png, what, skip=(): [(0.4, 0.4, 0.5, 0.5)]
    return r


def _click(r, run, driver, **args):
    return r._click_look(run, NS(tool="click_look", args={"look": "花", **args}, think=""), driver,
                         (0.0, 0.0, 1920.0, 1080.0))


def test_a_small_mark_the_pixel_feed_missed_still_counts_as_clicked():
    from cyber_worker.automation.live import Run
    clicks: list = []
    run = Run("r1", "三消")
    driver = _driver(np.full((600, 800, 3), 90, np.uint8), clicks, mark=True, feed=False)
    said = _click(_runner(), run, driver)
    assert "没有变化" not in said and len(run.pressed) == 1, said
    assert "都是这件事里点过的" in _click(_runner(), run, driver)  # 选上了：再点会取消，不点


def test_a_click_that_changed_nothing_visible_can_be_clicked_again():
    from cyber_worker.automation.live import Run
    clicks: list = []
    run = Run("r1", "三消")
    driver = _driver(np.full((600, 800, 3), 90, np.uint8), clicks, mark=False, feed=None)
    r = _runner()
    _click(r, run, driver)
    _click(r, run, driver)
    assert len(clicks) == 2 and run.pressed == []


@pytest.fixture(autouse=True)
def _steady_hand(monkeypatch):
    from helpers import Steady

    from cyber_worker.automation.agent.tools import screen
    monkeypatch.setattr(screen.ScreenTools, "_hand_rng", Steady(0))
