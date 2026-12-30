"""通用指针动作（W3C Actions 模型）和拟人化手势：不碰真窗口、不分平台。"""

import random

import pytest

from cyber_worker.automation.act import gestures
from cyber_worker.automation.act.actions import (
    MOUSE,
    TOUCH,
    Pause,
    PointerDown,
    PointerMove,
    PointerSequence,
    PointerUp,
    perform,
)


class Sink:
    def __init__(self, fail_on_move=False):
        self.log, self.fail_on_move = [], fail_on_move

    def down(self, point, button):
        self.log.append(("down", point, button))

    def move(self, point, pressed):
        if self.fail_on_move and pressed:
            raise RuntimeError("断了")
        self.log.append(("move", point, pressed))

    def up(self, point, button):
        self.log.append(("up", point, button))


def run(seq, sink=None):
    sink = sink or Sink()
    perform(seq, sink, sleep=lambda s: None)
    return sink.log


def test_a_swipe_is_down_moves_up_and_ends_on_target():
    seq = gestures.swipe((10.0, 500.0), (10.0, 100.0), random.Random(1))
    log = run(seq)
    assert [k for k, *_ in log][:2] == ["move", "down"] and log[-1][0] == "up"
    assert all(p for k, _, p in log[2:-1] if k == "move")  # 一路按着
    assert log[-1][1] == (10.0, 100.0)


def test_tap_and_double_tap():
    assert [k for k, *_ in run(gestures.tap((5.0, 5.0), random.Random(2)))] == ["move", "down", "up"]
    log = run(gestures.tap((5.0, 5.0), random.Random(2), MOUSE, count=2))
    assert [k for k, *_ in log] == ["move", "down", "up", "down", "up"]


def test_a_long_press_holds_for_the_given_time():
    seq = gestures.long_press((1.0, 1.0), 1.5, random.Random(3))
    assert Pause(1.5) in seq.actions


def test_scroll_swipes_split_and_stay_away_from_the_edges():
    area = (0.0, 0.0, 400.0, 800.0)
    seq = gestures.scroll_swipes("down", 1600.0, area, random.Random(4))
    assert sum(isinstance(a, PointerDown) for a in seq.actions) == 3
    downs = [i for i, a in enumerate(seq.actions) if isinstance(a, PointerDown)]
    start = seq.actions[downs[0] - 1]
    assert isinstance(start, PointerMove)
    assert 800 * gestures.EDGE_KEEP <= start.y <= 800 * (1 - gestures.EDGE_KEEP)
    ends = [seq.actions[i - 2] for i, a in enumerate(seq.actions) if isinstance(a, PointerUp)]
    assert ends[0].y < start.y  # 往下看：手指往上划


def test_a_pointer_left_down_by_an_error_is_released():
    seq = gestures.swipe((0.0, 0.0), (0.0, 300.0), random.Random(5))
    sink = Sink(fail_on_move=True)
    with pytest.raises(RuntimeError):
        run(seq, sink)
    assert sink.log[-1][0] == "up"


def test_pointer_type_must_be_one_of_the_three():
    assert PointerSequence(TOUCH).pointer_type == "touch"
    with pytest.raises(ValueError):
        PointerSequence("finger")
