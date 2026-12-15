"""借进直播窗的触屏窗口（投屏的手机 / 平板）：指针类型 touch，只留触屏上有的操作，滚动换成手指划，
打字、按键直接发给设备。不碰真窗口。"""

import itertools
import random
import sys

import pytest

from cyber_worker.flow.act import actions, human

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.flow.io import mac_live as m
from cyber_worker.flow.io.android import adb as adb_mod
from cyber_worker.flow.io.android import touch as device_touch
from cyber_worker.flow.io.mac import app_scroll as mac_scroll
from cyber_worker.flow.io.mac import app_touch
from cyber_worker.flow.io.mac import ax as mac_ax
from cyber_worker.flow.io.mac import programs as mac_programs
from cyber_worker.flow.io.mac.ax import Spot

WIN = (100.0, 50.0, 500.0, 800.0)


class Scrcpy:
    def localizedName(self):
        return "scrcpy"


class FakeGesture:
    def __init__(self, sent):
        self.sent = sent

    def focus(self):
        return True

    def prime(self, point, settle=0.0):
        self.sent.append(("prime", point))

    def move(self, point):
        self.sent.append(("move", point))

    def send(self, kind, point, **kw):
        self.sent.append((kind, point))


SCREEN = (1000, 1600)  # 假设备竖着拿时的像素


class FakeChannel:
    """设备上的控制服务：记下发出的触摸（动作、像素点）。"""

    def __init__(self, sent):
        self.sent = sent

    def natural_size(self):
        return SCREEN

    def touch(self, action, x, y, size, pressure=0.0):
        self.sent.append((action, (x, y)))

    def text(self, text):
        self.sent.append(("text", text))

    def key(self, code, meta=0, hold=0.0):
        self.sent.append(("key", code, meta, hold))


def tablet_app(monkeypatch, labels=()):
    a = m.MacApp(lambda *x: None)
    a._now = {"borrowed": True, "app": Scrcpy()}
    a._win = "win"
    a._seen = {f"s{i}": Spot((0.0, 0.0, 10.0, 10.0), t) for i, t in enumerate(labels)}
    sent: list = []
    monkeypatch.setattr(mac_ax, "frame_of", lambda e: WIN if e == "win" else None)
    monkeypatch.setattr(a, "_gesture_at", lambda x, y: FakeGesture(sent))
    monkeypatch.setattr(app_touch.device_touch, "shared", lambda serial="": FakeChannel(sent))
    monkeypatch.setattr(actions.time, "sleep", lambda s: None)
    return a, sent


def test_scrcpy_is_a_mobile_device():
    assert mac_programs.shown_name(Scrcpy()) == "移动设备"  # 手机还是平板从设备上读


@pytest.mark.parametrize("call, words", [
    (lambda a: a.press_key("f5"), "没有「f5」"),
    (lambda a: a.hover_at(10, 10), "没有悬停"),
    (lambda a: a.click_at(10, 10, "right"), "左键"),
    (lambda a: a.mouse_event("down", 10, 10, "middle"), "左键"),
])
def test_what_a_touch_screen_has_not_is_refused(monkeypatch, call, words):
    a, sent = tablet_app(monkeypatch)
    with pytest.raises(m.LiveError, match=words):
        call(a)
    assert sent == []


def test_typing_and_keys_go_to_the_device(monkeypatch):
    a, sent = tablet_app(monkeypatch)
    a.type_char("好")
    a.press_key("back")
    a.tap("cmd+a")
    a.hold_key("home", 1.5)
    assert sent == [("text", "好"), ("key", 4, 0, 0.0), ("key", 29, 0x3000, 0.0), ("key", 3, 0, 1.5)]


def test_device_keys_are_android_keycodes():
    assert device_touch.device_key("enter") == (66, 0)
    assert device_touch.device_key("Escape") == (4, 0)  # 电脑上的 esc 在设备上是返回
    assert device_touch.device_key("shift+z") == (54, 0x41)
    assert device_touch.device_key("hyper+a") is None and device_touch.device_key("f5") is None


def test_text_is_pasted_whatever_the_language(monkeypatch):
    import struct
    ch = device_touch.TouchChannel(None, None, "5.1")
    msgs: list = []
    monkeypatch.setattr(ch, "_send", msgs.append)
    monkeypatch.setattr(device_touch.time, "sleep", lambda s: None)
    ch.text("hi\n你好 OK")
    assert msgs[0] == struct.pack(">BqBI", 9, 0, 1, 2) + b"hi"  # 英文也走剪贴板：输入法中文模式不会吃掉
    assert [m[0] for m in msgs[1:3]] == [0, 0] and struct.unpack(">i", msgs[1][2:6])[0] == 66  # 回车按下、抬起
    assert msgs[3] == struct.pack(">BqBI", 9, 0, 1, 9) + "你好 OK".encode()


def test_each_device_gets_its_own_channel(monkeypatch):
    """接着好几台：每台一条通道；拔掉的那台的通道关掉；没说是哪台又分不出时说要先问。"""
    serials = ["A"]
    closed: list = []

    class FakeAdb:
        def __init__(self, exe, s=None):
            self.serial = s

        def devices(self):
            return list(serials)

    monkeypatch.setattr(device_touch, "Adb", FakeAdb)
    monkeypatch.setattr(device_touch, "find_adb", lambda: "adb")
    monkeypatch.setattr(device_touch, "server_jar", lambda: ("jar", "5.1"))
    monkeypatch.setattr(device_touch.TouchChannel, "close", lambda self: closed.append(self.adb.serial))
    monkeypatch.setattr(device_touch, "_SHARED", {})
    monkeypatch.setattr(device_touch, "RECHECK", 0.0)
    def one_device():
        if len(serials) > 1:
            raise adb_mod.SeveralDevices(["平板（甲）", "手机（乙）"])
        return serials[0], ""

    monkeypatch.setattr(device_touch, "one_device", one_device)
    first = device_touch.shared()
    assert device_touch.shared() is first and first.adb.serial == "A"
    serials[:] = ["A", "B"]
    assert device_touch.shared("B").adb.serial == "B" and device_touch.shared("A") is first
    with pytest.raises(device_touch.TouchError, match="ask_user"):
        device_touch.shared()
    serials[:] = ["B"]
    assert device_touch.shared("B").adb.serial == "B" and closed == ["A"]


def test_which_device_is_meant_by_the_words(monkeypatch):
    """说了名字就是那台，说了平板 / 手机按种类挑，都没说用选过的那台，没选过就分不出。"""
    monkeypatch.setattr(adb_mod, "connected_devices", lambda: [("P", "手机", "Pixel 6"), ("T", "平板", "vivo Pad3 Pro")])
    monkeypatch.setattr(adb_mod, "_CHOSEN", "")
    assert adb_mod.devices_named("平板") == [("T", "平板（vivo Pad3 Pro）")]
    assert adb_mod.devices_named("手机（Pixel 6）") == [("P", "手机（Pixel 6）")]
    with pytest.raises(adb_mod.SeveralDevices):
        adb_mod.one_device("移动设备")
    adb_mod.choose("T")
    assert adb_mod.one_device("移动设备") == ("T", "平板（vivo Pad3 Pro）")
    assert adb_mod.device_label() == "平板（vivo Pad3 Pro）"
    assert adb_mod.one_device("手机") == ("P", "手机（Pixel 6）")  # 说了是手机：不用选过的平板


def test_plugging_in_a_second_device_asks_which_to_use(monkeypatch):
    """又接上一台、变成两台：助手问用哪台，新接上的排第一；选了以后就用它。工作室起来时已经接着的不问。"""
    from cyber_worker.flow.io.android import watch
    from cyber_worker.studio.wiring import devices
    monkeypatch.setattr(adb_mod, "device_labels", lambda: [])
    monkeypatch.setattr(adb_mod, "connected_devices", lambda: [("P", "手机", "Pixel 6"), ("T", "平板", "vivo Pad3 Pro")])
    monkeypatch.setattr(adb_mod, "_CHOSEN", "")
    added: list = []
    w = watch.DeviceWatch(lambda label: None, find_adb=lambda: None, on_added=added.append)
    w._seen(["P"])
    w._seen(["P", "T"])
    assert added == [["T"]]
    w._seen(["T"])
    w._seen(["P", "T"])
    assert added == [["T"]]  # 刚断开又连上（线松了一下）：不再问
    w._seen(["T"])
    w.gone["P"] -= watch.RECONNECT
    w._seen(["P", "T"])
    assert added == [["T"], ["P"]]  # 拔掉好一阵再插上：再问

    class Live:
        def ask_aside(self, key, question, options, on_pick):
            self.asked = (question, options, on_pick)

    live = Live()
    devices.ask_which(live, ["T"])
    question, options, on_pick = live.asked
    assert "2 台" in question and [o["title"] for o in options] == ["平板（vivo Pad3 Pro）", "手机（Pixel 6）"]
    assert "平板" in on_pick(0) and adb_mod.chosen() == "T"


def test_wechat_on_the_tablet_is_operated_like_any_app(monkeypatch):
    a, sent = tablet_app(monkeypatch, ["微信", "通讯录", "发现", "我"])
    a.click_at(10, 10)
    assert sent


def test_login_prompts_do_not_stop_it(monkeypatch):
    a, sent = tablet_app(monkeypatch, ["账号已退出登录", "我知道了"])
    a.click_at(10, 10)
    assert sent


def test_scrolling_becomes_a_finger_swipe(monkeypatch):
    a, sent = tablet_app(monkeypatch)
    monkeypatch.setattr(a, "_shot", lambda: None)
    monkeypatch.setattr(mac_scroll.time, "sleep", lambda s: None)
    a.scroll("down", 5)
    kinds = [k for k, _ in sent]
    assert kinds[0] == device_touch.DOWN and kinds[-1] == device_touch.UP
    assert set(kinds[1:-1]) == {device_touch.MOVE}  # 没有滚轮、没有按键
    points = [p for _, p in sent]
    assert points[-1][1] < points[0][1]  # 往下看：手指往上划
    assert all(0 <= x < SCREEN[0] and 0 <= y < SCREEN[1] for x, y in points)


def test_long_scrolls_are_split_into_several_strokes(monkeypatch):
    a, sent = tablet_app(monkeypatch)
    a.swipe("down", WIN[3] * 2)
    assert sum(k == device_touch.DOWN for k, _ in sent) == 3  # 每下最多 gestures.STROKE_MAX 屏


def test_a_flick_is_short_starts_low_and_lifts_while_moving():
    """快划（刷下一条）：从区域中下部起手，只划 20–35%，抬手时手指还在动（不停），弧线朝拇指那一侧弯。"""
    from cyber_worker.flow.act import gestures
    area = (0.0, 0.0, 400.0, 900.0)
    for seed in range(20):
        rng = random.Random(seed)
        seq = gestures.scroll_swipes("down", 450.0, area, rng, human.HandProfile(thumb=1.0), fling=True)
        moves = [a for a in seq.actions if isinstance(a, actions.PointerMove)]
        start, end = moves[0], moves[-1]
        assert 0.6 * 900 <= start.y <= 0.8 * 900  # 拇指顺手的中下部
        assert 0.18 * 900 <= start.y - end.y <= 0.37 * 900  # 短：不是拖过大半个屏
        assert isinstance(seq.actions[-2], actions.PointerMove)  # 抬手前没停：还在动
        speeds = [((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5 / max(a.duration, 1e-6)
                  for b, a in itertools.pairwise(moves[1:-1])]
        assert speeds[-1] > 0.3 * max(speeds)  # 抬手时速度还在
        mid = moves[len(moves) // 2]
        line_x = start.x + (end.x - start.x) * (start.y - mid.y) / max(start.y - end.y, 1e-6)
        assert mid.x - line_x > -2  # 右手：往右鼓（容一点手抖）


def test_a_precise_drag_pauses_before_lifting():
    """要精确挪多少（读长内容拼图）：慢慢拖到位，停一下再抬手，不让惯性带跑。"""
    from cyber_worker.flow.act import gestures
    seq = gestures.scroll_swipes("down", 300.0, (0.0, 0.0, 400.0, 900.0), random.Random(1))
    assert isinstance(seq.actions[-2], actions.Pause)
    moves = [a for a in seq.actions if isinstance(a, actions.PointerMove)]
    assert round(moves[0].y - moves[-1].y) == 300


def test_window_points_become_device_pixels():
    # 竖着的窗口：标题栏下面是画面，画面按设备长宽比居中
    sink = device_touch.DeviceSink(FakeChannel([]), (0.0, 0.0, 500.0, 828.0))
    assert sink.size == SCREEN and sink.rect == (0.0, 28.0, 500.0, 800.0)
    assert sink._pixel((250.0, 428.0)) == (500.0, 800.0)
    assert sink._pixel((-5.0, 9999.0)) == (0.0, SCREEN[1] - 1.0)  # 画面外的按到边上
    wide = device_touch.DeviceSink(FakeChannel([]), (0.0, 0.0, 800.0, 528.0))  # 横着：宽高对调
    assert wide.size == (SCREEN[1], SCREEN[0])
    bare = device_touch.DeviceSink(FakeChannel([]), (0.0, 0.0, 500.0, 800.0))  # 助手开的投屏没有标题栏
    assert bare.rect == (0.0, 0.0, 500.0, 800.0)
    flat = device_touch.DeviceSink(FakeChannel([]), (0.0, 0.0, 800.0, 500.0))
    assert flat.size == (SCREEN[1], SCREEN[0]) and flat.rect == (0.0, 0.0, 800.0, 500.0)


def test_a_device_sits_between_the_menu_bar_and_the_input_bar_the_same_size_either_way():
    from cyber_worker.flow.io.android import frame
    screen = (100.0, 0.0, 1920.0, 1080.0)
    for kind, natural in (("手机", (1080, 2400)), ("平板", (1600, 2560))):
        up = frame.fit(screen, natural, kind, landscape=False)
        side = frame.fit(screen, natural, kind, landscape=True)
        assert (round(up[2], 3), round(up[3], 3)) == (round(side[3], 3), round(side[2], 3))  # 只是转个方向
        b = frame.bezel(kind, up[2])
        top_gap = up[1] - b - frame.MENU_BAR
        bottom_gap = 1080 * (1 - frame.INPUT_SHARE) - (up[1] + up[3] + b)
        assert abs(top_gap - bottom_gap) < 0.5 and abs(top_gap - 1080 * frame.GAP_SHARE) < 0.5  # 竖放撑满、上下一样
        assert abs(up[0] + up[2] / 2 - (100 + 960)) < 0.5  # 水平居中


def test_swipe_path_is_curved_and_ends_on_target():
    rng = random.Random(3)
    path = human.swipe_path((0.0, 0.0), (0.0, -400.0), rng)
    assert path[-1][:2] == (0.0, -400.0)
    assert 0.12 <= sum(dt for _, _, dt in path) <= 1.2
    assert max(abs(x) for x, _, _ in path[:-1]) > 1  # 不是直线
    ys = [-y for _, y, _ in path]
    steps = [b - a for a, b in zip([0.0, *ys], ys, strict=False)]
    fast = steps.index(max(steps))
    assert fast < len(steps) / 2  # 对数正态：先快后慢，最快的一段在前半


def test_device_name_is_read_from_the_device():
    from cyber_worker.flow.io.android import adb as adb_mod

    class Props:
        def __init__(self, props):
            self.props = props

        def prop(self, name):
            return self.props.get(name, "")

        def shell(self, command, check=True):
            return self.props.get("settings", "null") + "\n"

    assert adb_mod.device_name(Props({"ro.vivo.market.name": "vivo Pad3 Pro", "ro.product.model": "PA2473"})) \
        == "vivo Pad3 Pro"
    assert adb_mod.device_name(Props({"settings": "Pixel 6", "ro.product.brand": "google",
                                      "ro.product.model": "Pixel 6"})) == "Pixel 6"
    assert adb_mod.device_name(Props({"ro.product.brand": "Xiaomi", "ro.product.model": "23046RP50C"})) \
        == "Xiaomi 23046RP50C"
    assert adb_mod.device_name(Props({"ro.product.brand": "OnePlus", "ro.product.model": "OnePlus 12"})) \
        == "OnePlus 12"


def test_phone_or_tablet_is_read_from_the_device():
    from cyber_worker.flow.io.android import adb as adb_mod

    class Dev:
        def __init__(self, props, size="", dpi=""):
            self.props, self.size, self.dpi = props, size, dpi

        def prop(self, name):
            return self.props.get(name, "")

        def shell(self, cmd, check=True):
            return self.size if "size" in cmd else self.dpi

    assert adb_mod.device_kind(Dev({"ro.build.characteristics": "tablet"})) == "平板"
    assert adb_mod.device_kind(Dev({}, "Physical size: 1080x2400", "Physical density: 440")) == "手机"
    assert adb_mod.device_kind(Dev({}, "Physical size: 2064x3096", "Physical density: 400")) == "平板"
    assert adb_mod.device_kind(Dev({})) == "移动设备"


def test_a_borrowed_mobile_window_is_a_touch_pointer(monkeypatch):
    a, _ = tablet_app(monkeypatch)
    assert a.pointer_type() == "touch"
    a._now = {"borrowed": True, "app": type("Other", (), {"localizedName": lambda self: "Safari"})()}
    assert a.pointer_type() == "mouse"


def test_mobile_words_name_the_mirrored_device():
    assert mac_programs.is_mobile("平板") and mac_programs.is_mobile("手机（vivo X200）")
    assert mac_programs.is_mobile("移动设备") and not mac_programs.is_mobile("微信")


def test_device_list_from_adb_keeps_only_connected_real_devices():
    from cyber_worker.flow.io.android import watch
    assert watch.parse("400E3F02Y300000\tdevice\nemulator-5554\tdevice\nABC\tunauthorized\n") == ["400E3F02Y300000"]
    assert watch.parse("") == []


def test_unplugging_is_reported_once(monkeypatch):
    from cyber_worker.flow.io.android import adb as adb_mod
    from cyber_worker.flow.io.android import watch
    monkeypatch.setattr(adb_mod, "device_labels", lambda: ["平板（vivo Pad3 Pro）"])
    told = []
    w = watch.DeviceWatch(told.append, find_adb=lambda: None)
    w._seen(["400E3F02Y300000"])
    w._seen([])
    w._seen([])
    assert told == ["平板（vivo Pad3 Pro）", ""]  # 一开始接着的在后台读到时报一次；拔掉报一次


def test_plugged_but_not_allowed_is_waiting(monkeypatch):
    from cyber_worker.flow.io.android import adb as adb_mod
    from cyber_worker.flow.io.android import watch
    monkeypatch.setattr(adb_mod, "device_labels", lambda: [])
    assert watch.parse("ABC\tunauthorized\n", watch.WAITING) == ["ABC"]
    told = []
    w = watch.DeviceWatch(told.append, find_adb=lambda: None)
    w._seen([], waiting=True)
    assert w.waiting and told == [""]  # 插上没授权：报一次，设置页改说「点允许」
    monkeypatch.setattr(adb_mod, "device_labels", lambda: ["平板（vivo Pad3 Pro）"])
    w._seen(["ABC"])
    assert not w.waiting and told == ["", "平板（vivo Pad3 Pro）"]


def test_a_flick_that_moves_nothing_is_tried_again_as_a_slow_drag(monkeypatch):
    """触屏上快甩没反应（有的页面只认拖）：换成手指按住慢慢拖，再看动没动。"""
    from cyber_worker.flow.io.mac import app_scroll

    class Phone:
        _unsure, _win = None, object()
        scroll_moved = None

        def __init__(self, moved):
            self.moved, self.swipes = list(moved), []

        def touch(self):
            return True

        def _shot(self):
            return "before"

        def swipe(self, direction, points, ref=None, fling=False):
            self.swipes.append(fling)

        def _shown_change(self, shot):
            return self.moved.pop(0)

    monkeypatch.setattr(app_scroll.ax, "frame_of", lambda _w: (0.0, 0.0, 400.0, 900.0))
    stuck = Phone([False, True])
    app_scroll.ScrollMixin.scroll(stuck, "down")
    assert stuck.swipes == [True, False] and stuck.scroll_moved is True
    fine = Phone([True])
    app_scroll.ScrollMixin.scroll(fine, "down")
    assert fine.swipes == [True]  # 甩动了就不再拖（翻到下一条视频时不会多翻一条）


def test_a_shell_that_exited_is_started_again(monkeypatch, tmp_path):
    """外壳小进程退出了（还没被回收的也算）：再借设备时重新开一个，不当它还在。"""
    from cyber_worker.flow.io.mac import device_shell

    class Proc:
        def __init__(self, *_a, **_k):
            self.pid, self.done = 4242, None

        def poll(self):
            return self.done

    started: list = []
    monkeypatch.setattr(device_shell.subprocess, "Popen", lambda *a, **k: started.append(Proc()) or started[-1])
    monkeypatch.setattr(device_shell, "_pid_file", lambda pid: tmp_path / f"{pid}.pid")
    monkeypatch.setattr(device_shell, "alive", lambda _pid: True)  # 僵尸进程：系统说还在
    monkeypatch.setattr(device_shell, "_STARTED", {})
    device_shell.ensure(7, (1080, 2400), "手机")
    device_shell.ensure(7, (1080, 2400), "手机")
    assert len(started) == 1
    started[0].done = 0
    (tmp_path / "7.pid").unlink()
    device_shell.ensure(7, (1080, 2400), "手机")
    assert len(started) == 2


def test_process_audio_at_another_rate_becomes_48k():
    """输出设备是 44.1 kHz：按进程抓到的声音换成 48 kHz 再进录像（长度按比例、两个声道都在）。"""
    import numpy as np

    from cyber_worker.flow.io.mac.process_audio import resample
    pcm = np.stack([np.arange(441, dtype=np.int16), -np.arange(441, dtype=np.int16)], axis=1)
    out = resample(pcm, 44_100)
    assert out.shape == (480, 2) and out[-1, 0] == 440 and out[-1, 1] == -440
    assert resample(pcm, 48_000) is pcm


def test_the_device_volume_follows_the_computer_and_comes_back():
    """投屏时设备媒体音量跟着电脑音量（静音 = 0）；投屏关了调回原来的。"""
    from cyber_worker.flow.io.android import volume

    class Dev:
        def __init__(self):
            self.level, self.sets = 8, []

        def shell(self, command, check=True):
            if "--get" in command:
                return f"[V] volume is {self.level} in range [0..25]"
            self.level = int(command.split()[-1])
            self.sets.append(self.level)
            return ""

    dev, mac = Dev(), [40.0]
    f = volume.VolumeFollower(dev, lambda: mac[0])
    f.tick()
    f.tick()
    assert dev.sets == [10]  # 40% → 25 档里的 10，没变就不再调
    mac[0] = None
    f.tick()
    assert dev.level == 0
    f.restore()
    assert dev.level == 8


def test_stopping_a_mirror_only_stops_our_own_running_one(monkeypatch):
    """关投屏只关这次自己开的、还在跑的：已经退了或不是自己开的进程号不碰。"""
    from cyber_worker.flow.io.android import mirror

    class Proc:
        def __init__(self, pid, alive):
            self.pid, self.alive, self.sent = pid, alive, []

        def poll(self):
            return None if self.alive else 0

        def send_signal(self, sig):
            self.sent.append(sig)

    running, ended = Proc(101, True), Proc(102, False)
    monkeypatch.setattr(mirror, "_OWN", {101: running, 102: ended})
    mirror.stop(101)
    mirror.stop(102)
    mirror.stop(103)  # 不是自己开的
    assert running.sent and not ended.sent and mirror._OWN == {}


def test_device_watch_survives_a_failing_read(monkeypatch):
    """读设备名出错不能让插拔检测线程停掉。"""
    from cyber_worker.flow.io.android import watch

    def boom(*a):
        raise KeyError("x")

    class Out:
        def __init__(self):
            block = b"ABC\tdevice\n"
            self.data = [b"%04x" % len(block), block, b""]

        def read(self, n):
            return self.data.pop(0)

    class Proc:
        stdout = Out()

    monkeypatch.setattr(watch.subprocess, "Popen", lambda *a, **k: Proc())
    w = watch.DeviceWatch(lambda label: None, find_adb=lambda: None)
    monkeypatch.setattr(w, "_seen", boom)
    w._follow(["adb", "track-devices"])  # 不抛出：出错记日志，读到头正常返回
