"""后台鼠标手势：每个事件写什么、发给哪个窗口。不发真事件。"""

import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.automation.io import mac_live as m
from cyber_worker.automation.io import mac_post as p


def test_focus_record_names_the_window():
    r = p.focus_record(0x0102BA45)
    assert len(r) == 0xF8 and r[0x04] == 0xF8 and r[0x08] == 0x0D and r[0x8A] == 0x01
    assert r[0x3C:0x40] == bytes([0x45, 0xBA, 0x02, 0x01])


def test_every_event_carries_window_pid_and_gesture():
    f = p.stamps(pid=7, window=42, phase=p.PHASE_GESTURE, subtype=p.SUBTYPE_PLAIN, state=2, button=1, gesture=99)
    assert f[p.F_WINDOW] == f[p.F_UNDER] == f[p.F_UNDER_CAN_HANDLE] == 42
    assert (f[p.F_PID], f[p.F_GESTURE], f[p.F_CLICK_STATE], f[p.F_BUTTON]) == (7, 99, 2, 1)


def test_location_is_inside_the_window_on_new_systems():
    assert p.stamp_location((300, 450), (200, 400), local=True) == (100, 50)
    assert p.stamp_location((300, 450), (200, 400), local=False) == (300, 450)
    assert p.stamp_location(p.OFF_SCREEN, (200, 400), local=True) == p.OFF_SCREEN


class _Recorder:
    def __init__(self, window):
        self.window, self.sent, self.focused, self.primed = window, [], 0, 0

    def focus(self):
        self.focused += 1

    def prime(self, point, settle=None):
        self.primed += 1

    def send(self, kind, point, **kw):
        self.sent.append((kind, point))
        self.states = [*getattr(self, "states", []), kw.get("state")]


def _app(monkeypatch):
    a = m.MacApp.__new__(m.MacApp)
    a._held = None
    made = []

    def gesture_at(x, y):
        made.append(_Recorder(len(made) + 1))
        return made[-1]

    monkeypatch.setattr(a, "_gesture_at", gesture_at)
    return a, made


def test_a_drag_is_one_gesture_from_press_to_release(monkeypatch):
    a, made = _app(monkeypatch)
    a.mouse_event("down", 10, 10)
    a.mouse_event("drag", 20, 10)
    a.mouse_event("up", 30, 10)
    assert len(made) == 1
    g = made[0]
    assert (g.focused, g.primed) == (1, 1)
    assert [pt for _, pt in g.sent] == [(10, 10), (20, 10), (30, 10)]
    assert a._held is None


def test_double_click_is_one_gesture_with_the_click_count_on_each_press(monkeypatch):
    """双击的两下是同一个手势：只抢一次焦点、只垫一下，第二下标第 2 下，网页才认成双击。"""
    a, made = _app(monkeypatch)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    a.click_at(5, 5, count=2)
    assert len(made) == 1 and (made[0].focused, made[0].primed) == (1, 1)
    assert made[0].states == [1, 1, 2, 2]
