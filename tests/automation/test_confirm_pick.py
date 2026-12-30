"""按看到的点之前核对：不是要找的换下一个，都不是就不点；核对不了照常点。点完整页换了要说先对照画面。"""
from types import SimpleNamespace as NS

import numpy as np
import pytest
from live_fakes import D, FakeDriver, agent_runner, wait_end

from cyber_worker.automation.agent.tools.confirm_pick import TRIES, confirmed, crop
from cyber_worker.automation.live import LiveRunner, Run

BOXES = [(0.1, 0.1, 0.2, 0.2), (0.4, 0.4, 0.5, 0.5), (0.7, 0.7, 0.8, 0.8)]
BIG = np.full((600, 800, 3), 90, np.uint8)


def _click(is_it, *, turns=False, chat=False, **args):
    clicks, screen = [], BIG.copy()

    def click(x, y):
        clicks.append((x, y))
        if turns:
            screen[:] = np.random.default_rng(1).integers(0, 255, screen.shape, np.uint8)
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=lambda: screen.copy(),
                elements=lambda: [("e1", "首页")], click_at=click, rect=lambda ref: None,
                app_name=lambda: "聊天")
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.0, 0.0, 1.0, 1.0)
    r.locate_all = lambda png, what, skip=(): BOXES[:2]
    r.is_it, r.chatty = is_it, lambda program: chat
    said = r._click_look(Run("r1", "看评论"), NS(tool="click_look", args={"look": "评论图标", **args}, think=""), driver,
                         (0.0, 0.0, 1920.0, 1080.0))
    return said, clicks


def test_nothing_is_clicked_when_every_candidate_is_something_else():
    said, clicks = _click(lambda png, what: (False, "爱心"))
    assert not clicks and "画面上没找到" in said and "「爱心」" in said


def test_the_next_candidate_is_used_when_the_first_is_wrong():
    answers = iter([(False, "爱心"), (True, "气泡")])
    _, clicks = _click(lambda png, what: next(answers))
    assert len(clicks) == 1 and 320 <= clicks[0][0] <= 400


def test_an_unsure_or_missing_check_never_blocks_the_click():
    assert len(_click(lambda png, what: (None, ""))[1]) == 1
    assert len(_click(None)[1]) == 1


def test_choosing_all_is_not_checked_one_by_one():
    def never(png, what):
        raise AssertionError("选出所有符合的不逐个问")
    assert len(_click(never, all=True)[1]) == 2


def test_a_page_that_changed_asks_to_compare_before_going_on():
    said, _ = _click(lambda png, what: (True, "气泡"), turns=True)
    assert "先对照现在的画面" in said and "提交前再看一遍" not in said


def test_only_a_few_are_checked_and_a_box_at_the_edge_can_be_cut():
    asked = []
    confirmed(lambda p, w: (asked.append(1), (False, "x"))[1], BIG, BOXES * 3, "花")
    assert len(asked) == TRIES
    assert crop(BIG, (0.0, 0.0, 0.02, 0.02)).startswith(b"\x89PNG")


def test_in_a_chat_app_an_unsure_check_does_not_press():
    """聊天软件里点错图标会惊动别人：拿不准也不点。"""
    said, clicks = _click(lambda png, what: (None, "屏幕"), chat=True)
    assert not clicks and "没找到" in said
    assert len(_click(lambda png, what: (True, "时钟"), chat=True)[1]) == 1


@pytest.mark.parametrize("chat,answer,pressed", [(True, (False, "屏幕共享"), False), (True, (None, ""), False),
                                                 (True, (True, "时钟"), True), (False, (False, "屏幕共享"), True)])
def test_an_unnamed_icon_is_named_before_it_is_pressed_in_a_chat_app(chat, answer, pressed):
    driver = FakeDriver(page=(("e1", "图标（右上方，从右数第 6 个）"), ("e2", "发送")))
    driver.geometry = lambda: NS(x=1900.0, y=0.0, width=800.0, height=600.0, scale=1.0)
    driver.capture, driver.app_name = (lambda: BIG.copy()), (lambda: "聊天")
    r, _, _, _ = agent_runner([D("open", target="聊天"), D("click", target="e1"), D("finish", result="好")], driver)
    r.chatty, r.is_it = (lambda program: chat), (lambda png, what: answer)
    r.start("找聊天记录")
    wait_end(r)
    assert (("click", "e1") in driver.calls) is pressed
