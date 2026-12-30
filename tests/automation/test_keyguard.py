"""设备的锁屏和通知面板：从系统读状态，没设密码的直接解开；手指划屏 swipe 的方向、起点。不碰真设备。"""

import random

import pytest

from cyber_worker.automation.act import gestures
from cyber_worker.automation.io.android import keyguard
from cyber_worker.engine import planner
from cyber_worker.engine.planner.tools.screen import _swipe_form

AREA = (100.0, 50.0, 400.0, 900.0)


def dump(showing=False, secure=False, on=True, focus="com.app/.Main"):
    return (f"      showing={str(showing).lower()}\n      secure={str(secure).lower()}\n"
            f"      screenState=SCREEN_STATE_{'ON' if on else 'OFF'}\n  mCurrentFocus=Window{{1 u0 {focus}}}\n")


class Device:
    """假设备：记下命令；没设密码时解锁命令有用。"""

    def __init__(self, **kw):
        self.now, self.sent = {"showing": True, "secure": False, "on": True, "focus": "NotificationShade", **kw}, []

    def shell(self, command, timeout=0, check=True):
        if command == keyguard.QUERY:
            return dump(**self.now)
        self.sent.append(command)
        if "WAKEUP" in command:
            self.now["on"] = True
        if "dismiss-keyguard" in command and not self.now["secure"]:
            self.now.update(showing=False, focus="com.launcher/.Home")
        return ""


def test_a_dark_locked_phone_without_a_password_is_woken_and_unlocked():
    d = Device(on=False)
    assert keyguard.unlock(d, sleep=lambda s: None) == ""
    assert [("WAKEUP" in c, "dismiss" in c) for c in d.sent] == [(True, False), (False, True)]


def test_a_password_is_left_to_the_user():
    d = Device(secure=True)
    assert keyguard.unlock(d, sleep=lambda s: None) == keyguard.LOCKED_NOTE
    assert not any("dismiss" in c for c in d.sent)


def test_an_open_phone_is_left_alone():
    d = Device(showing=False, focus="com.app/.Main")
    assert keyguard.unlock(d, sleep=lambda s: None) == "" and d.sent == []


@pytest.mark.parametrize("kw, note", [
    ({"showing": True, "focus": "NotificationShade"}, keyguard.KEYGUARD_NOTE),  # 锁屏的焦点窗口也叫这个名字：不当成通知栏
    ({"focus": "NotificationShade"}, keyguard.SHADE_NOTE),
    ({"on": False}, keyguard.ASLEEP_NOTE),
    ({}, ""),
])
def test_the_model_is_told_what_covers_the_screen(kw, note):
    assert keyguard.parse(dump(**kw)).note() == note


@pytest.mark.parametrize("direction, axis, sign", [("up", 1, -1), ("down", 1, 1), ("left", 0, -1), ("right", 0, 1)])
def test_a_swipe_goes_where_the_finger_goes(direction, axis, sign):
    for seed in range(30):
        points = gestures.finger_swipe(direction, AREA, random.Random(seed)).points()
        assert (points[-1][axis] - points[0][axis]) * sign > 0.3 * AREA[2 + axis]
        assert all(AREA[0] <= x <= AREA[0] + AREA[2] and AREA[1] <= y <= AREA[1] + AREA[3] for x, y in points[:1] + points[-1:])


def test_the_default_upward_swipe_starts_below_the_lock_icon():
    """锁屏的锁图标在画面高度 70%–78%：从它上面起手往上划解不开。"""
    for seed in range(50):
        y = gestures.finger_swipe("up", AREA, random.Random(seed)).points()[0][1]
        assert (y - AREA[1]) / AREA[3] > 0.79


def test_a_swipe_can_start_at_the_very_edge():
    x, y = gestures.finger_swipe("down", AREA, random.Random(1), start=(0.5, 0.0), length=0.5).points()[0]
    assert x == 300.0 and AREA[1] < y < AREA[1] + 10


@pytest.mark.parametrize("args", [{}, {"direction": "north"}, {"direction": "up", "from": [500]},
                                  {"direction": "up", "from": [500, 1200]}, {"direction": "up", "distance": 0}])
def test_a_malformed_swipe_is_sent_back(args):
    with pytest.raises(planner.Rejected):
        _swipe_form("swipe", args, None)


def test_a_page_that_forbids_screenshots_is_told_apart():
    lock = "    showing=false\n    secure=false\n    screenState=SCREEN_STATE_ON\n"
    page = ("  mCurrentFocus=Window{ce1 u0 com.example/com.example.Login}\n  Window #1 Window{aa u0 NotificationShade}:\n"
            "  Window #2 Window{ce1 u0 com.example/com.example.Login}:\n      fl=LAYOUT_IN_SCREEN SECURE SPLIT_TOUCH\n"
            "  Window #3 Window{bb u0 com.example/com.example.Main}:\n")
    now = keyguard.parse(lock + page)
    assert now.hidden and not now.shade and now.note() == keyguard.HIDDEN_NOTE
    assert not keyguard.parse(lock + page.replace("mCurrentFocus=Window{ce1", "mCurrentFocus=Window{bb")).hidden
