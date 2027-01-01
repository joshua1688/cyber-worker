"""多指手势、长按拖动、设备固定动作：手指编号、轨迹和参数检查。不碰真设备。"""
import math
import random
import types

import pytest

from cyber_worker.automation.act import multi_touch
from cyber_worker.automation.act.actions import perform_together
from cyber_worker.automation.agent.tools import touch_gestures
from cyber_worker.automation.io.android import device
from cyber_worker.engine import planner
from cyber_worker.engine.planner.tools.screen import _device_form, _gesture_form

AREA = (100.0, 50.0, 400.0, 900.0)
CENTER = (300.0, 500.0)


class Sink:
    def __init__(self, log, finger):
        self.log, self.finger = log, finger

    def down(self, p, _b):
        self.log.append(("down", self.finger, p))

    def move(self, p, pressed):
        if pressed:
            self.log.append(("move", self.finger, p))

    def up(self, p, _b):
        self.log.append(("up", self.finger, p))


def play(seqs):
    log: list = []
    perform_together([(s, Sink(log, n)) for n, s in enumerate(seqs)], sleep=lambda s: None)
    return log


def gap(log, which):
    ends = {f: p for kind, f, p in (log if which == "end" else reversed(log))}
    return math.dist(ends[0], ends[1])


def inside(log):
    x, y, w, h = AREA
    return all(x <= p[0] <= x + w and y <= p[1] <= y + h for _, _, p in log)


@pytest.mark.parametrize("scale", [2.0, 0.5, 8.0])
def test_a_pinch_moves_two_fingers_at_the_same_time(scale):
    log = play(multi_touch.pinch(CENTER, scale, AREA, random.Random(1)))
    kinds = [(k, f) for k, f, _ in log]
    assert max(kinds.index(("down", 0)), kinds.index(("down", 1))) < min(kinds.index(("up", 0)), kinds.index(("up", 1)))
    assert (gap(log, "end") > gap(log, "start")) == (scale > 1) and inside(log)


def test_a_pinch_near_the_edge_stays_on_the_screen():
    assert inside(play(multi_touch.pinch((130.0, 80.0), 2.0, AREA, random.Random(2))))


def test_rotation_turns_clockwise_and_keeps_the_distance():
    log = play(multi_touch.rotate(CENTER, 90, AREA, random.Random(3)))
    path = [p for _, f, p in log if f == 1]
    turned = [math.atan2(p[1] - CENTER[1], p[0] - CENTER[0]) for p in (path[0], path[-1])]
    assert math.degrees(turned[1] - turned[0]) == pytest.approx(90, abs=1)  # 屏幕坐标往下为正：变大就是顺时针
    assert gap(log, "end") == pytest.approx(gap(log, "start"), abs=1)


def test_three_fingers_swipe_side_by_side():
    log = play(multi_touch.multi_swipe("up", 3, AREA, random.Random(4)))
    assert {f for _, f, _ in log} == {0, 1, 2} and inside(log)
    for finger in range(3):
        ys = [p[1] for _, f, p in log if f == finger]
        assert ys[0] - ys[-1] > 0.3 * AREA[3]


def test_holding_then_dragging_never_lifts():
    seq = multi_touch.hold_drag((200, 200), (400, 700), random.Random(5))
    log = play([seq])
    assert [k for k, _, _ in log if k != "move"] == ["down", "up"] and math.dist(log[-1][2], (400, 700)) < 1
    assert seq.actions[2].duration == multi_touch.PICK_UP


def test_one_finger_holds_while_the_other_taps():
    log = [(k, f) for k, f, _ in play(multi_touch.hold_tap((150, 800), (420, 800), 3, random.Random(6))) if k != "move"]
    assert log == [("down", 0), *[("down", 1), ("up", 1)] * 3, ("up", 0)]


def test_fingers_are_lifted_when_the_device_goes_away():
    log: list = []

    class Broken(Sink):
        def move(self, p, pressed):
            if pressed:
                raise OSError("断了")
    pair = multi_touch.pinch(CENTER, 2, AREA, random.Random(7))
    with pytest.raises(OSError):
        perform_together([(pair[0], Broken(log, 0)), (pair[1], Broken(log, 1))], sleep=lambda s: None)
    assert sorted(f for k, f, _ in log if k == "down") == sorted(f for k, f, _ in log if k == "up")


@pytest.mark.parametrize("args, words", [
    ({"kind": "pinch"}, "scale"), ({"kind": "pinch", "scale": 1}, "scale"), ({"kind": "rotate", "degrees": 0}, "degrees"),
    ({"kind": "multi_swipe", "direction": "up", "fingers": 1}, "swipe"), ({"kind": "hold_drag", "target": "e1"}, "到哪里"),
    ({"kind": "pinch", "scale": 2, "at": [1, 2000]}, "1000"), ({"kind": "wave"}, "kind"),
])
def test_a_badly_written_gesture_says_what_is_missing(args, words):
    with pytest.raises(planner.Rejected, match=words):
        _gesture_form("gesture", args, None)


def test_gesture_and_device_names_read_like_what_the_hand_does():
    ok = {"kind": "hold_drag", "target": "e1", "to_at": [500, 500]}
    assert _gesture_form("gesture", ok, None) is ok
    assert touch_gestures.gesture_name({"kind": "pinch", "scale": 0.5}) == "双指缩小"
    assert touch_gestures.gesture_name({"kind": "multi_swipe", "direction": "left", "fingers": 3}) == "三指往左划"
    assert touch_gestures.device_name({"action": "open_app", "app": "抖音"}) == "打开「抖音」"
    with pytest.raises(planner.Rejected, match="app"):
        _device_form("device", {"action": "open_app"}, planner.Situation(task="打开应用"))
    phone = planner.Situation(task="打开百度地图看看", devices=("手机（Pixel 6）：微信、百度、百度地图",))
    assert _device_form("device", {"action": "open_app"}, phone)["app"] == "百度地图"  # 只提到一个：就是它


@pytest.mark.parametrize(("thoughts", "think", "app"), [
    ((), "先退出淘宝，再打开微信找公众号", "微信"),
    (("back 没反应，直接回桌面，再打开微信找公众号",), "回到桌面了，找应用", "微信"),   # 这一步没说，看上一步的
    (("打开淘宝看看",), "淘宝要登录，改成打开 「百度地图」查", "百度地图"),
    ((), "不打开微信，换个办法", None), ((), "打开微信或者打开淘宝都行", None), ((), "打开挂号软件", None)])
def test_a_missing_app_name_is_taken_from_the_thought(thoughts, think, app):
    s = planner.Situation(task="帮我查挂号", devices=("手机（Pixel 6）：微信、淘宝、百度、百度地图",), thoughts=thoughts)
    raw = {"think": think, "tool": "device", "args": {"action": "open_app"},
           "goal": "查挂号", "task_title": "查挂号", "strategy": "用应用查"}
    if app is None:
        with pytest.raises(planner.Rejected, match=r"装着的里挑.*微信"):
            planner.check(raw, s)
    else:
        assert planner.check(raw, s).args["app"] == app


LISTED = """[server] List of apps:
 * 设置                             com.android.settings
 - WiFiAnalyzer                   com.vrem.wifianalyzer
 - 抖音                             com.ss.android.ugc.aweme
"""


class FakeAdb:
    serial, exe = "S1", "adb"

    def __init__(self):
        self.ran: list[str] = []
        self.turned = 90

    def shell(self, command, **_k):
        self.ran.append(command)
        if command.startswith("cmd package"):
            return "priority=0\ncom.ss.android.ugc.aweme/.main.MainActivity\n"
        if command == "wm user-rotation":
            return "free"
        if "mCurrentRotation" in command:
            return f"mCurrentRotation=ROTATION_{self.turned}"
        return "mCurrentFocus=Window{1 u0 com.ss.android.ugc.aweme/.main.MainActivity}"


def test_an_app_is_opened_by_the_name_on_its_icon(monkeypatch):
    monkeypatch.setattr(device.shutil, "which", lambda n: "scrcpy")
    monkeypatch.setattr(device.subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=LISTED))
    monkeypatch.setattr(device, "_APPS", {})
    adb = FakeAdb()
    assert device.open_app(adb, "抖音", sleep=lambda s: None) == "抖音"
    assert "am start -n 'com.ss.android.ugc.aweme/.main.MainActivity'" in adb.ran
    assert not any("force-stop" in c for c in adb.ran)
    device.open_app(adb, "抖音", sleep=lambda s: None, again=True)
    assert any(c == "am force-stop com.ss.android.ugc.aweme" for c in adb.ran)
    assert device.pages_open(adb, "抖音") == 1  # 读不出
    task = "* Task{1 #2 type=standard A=1:com.ss.android.ugc.aweme U=0 visible=true sz=4}"
    monkeypatch.setattr(adb, "shell", lambda c, **_k: task)
    assert device.pages_open(adb, "抖音") == 4
    monkeypatch.undo()
    monkeypatch.setattr(device, "apps", lambda _adb: {"抖音": "com.ss.android.ugc.aweme"})
    with pytest.raises(device.DeviceActionError, match="没装"):
        device.open_app(adb, "银河护卫队", sleep=lambda s: None)


def test_the_rotation_setting_is_put_back():
    adb = FakeAdb()
    device.rotate(adb, "landscape", sleep=lambda s: None)
    device.rotate(adb, "portrait")
    device.restore_rotation(adb)
    turns = [c.removeprefix("wm user-rotation").strip() for c in adb.ran if c.startswith("wm")]
    assert turns == ["", "lock 1", "lock 0", "free"]


def test_an_app_that_cannot_turn_sideways_is_reported():
    adb = FakeAdb()
    adb.turned = 0
    with pytest.raises(device.DeviceActionError, match="不支持横屏"):
        device.rotate(adb, "landscape", sleep=lambda s: None)
    device.restore_rotation(adb)


def test_a_phone_with_a_password_is_not_opened_behind_the_lock(monkeypatch):
    monkeypatch.setattr(device.keyguard, "unlock", lambda adb, sleep: "请用户解开")
    adb = FakeAdb()
    with pytest.raises(device.DeviceActionError, match="请用户解开"):
        device.open_app(adb, "抖音", sleep=lambda s: None)
    assert adb.ran == []
