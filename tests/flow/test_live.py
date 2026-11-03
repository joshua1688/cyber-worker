"""助手的任务：先找能复用的流程，有就换数字回放，没有才新建、边做边录。收尾一定干净。"""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from cyber_worker.flow.io.base import CalibrationError, WindowGeometry
from cyber_worker.flow.live import (
    BackgroundIO,
    LiveBusy,
    LiveError,
    LiveRunner,
    expected,
    parse_sum,
    same_number,
)


class FakeDisplay:
    def __init__(self):
        self.stopped = False

    def start(self):
        return (1920.0, 0.0, 1920.0, 1080.0)

    def frame(self):
        return b"jpeg"

    def stop(self):
        self.stopped = True


class FakeTarget:
    def __init__(self, shown="2", open_error=None, hold=None):
        self.shown, self.open_error, self.hold = shown, open_error, hold
        self.pressed = []
        self.closed = False

    def open(self):
        if self.open_error:
            raise self.open_error

    def move_to(self, x, y):
        return (x, y, 230.0, 400.0)

    def app_name(self):
        return "Calculator"

    def geometry(self):
        return WindowGeometry(2000.0, 100.0, 230.0, 400.0, scale=2.0, handle=7)

    def capture(self):
        return np.zeros((800, 460, 3), np.uint8)

    def locate(self, name):
        return (2010.0, 200.0, 40.0, 40.0)

    def press(self, name):
        if self.hold:
            self.hold.wait(2)
        self.pressed.append(name)

    def press_at(self, x, y):
        self.pressed.append((x, y))

    def type_char(self, ch):
        self.pressed.append(f"字:{ch}")

    def read(self):
        return self.shown, (2010.0, 120.0, 100.0, 30.0)

    def close(self):
        self.closed = True


class FakeLibrary:
    def __init__(self, existing=None):
        self.existing = existing
        self.saved = None
        self.replayed = None
        self.result = ("ok", "")

    def find(self, name):
        return self.existing

    def save_built(self, name, app, geo, reference, anchor, steps):
        self.saved = (name, app, anchor, [(s.label, s.text, s.crop is not None) for s in steps])
        return "calculator/flows/x.yaml"

    def labels(self, flow_id):
        return ["按 AC", "输入 {算式}", "按 ="]

    def replay(self, flow_id, variables, io, gate):
        self.replayed = (flow_id, variables)
        io.move_mouse(2030.0, 220.0)
        io.click("left")
        for ch in variables["算式"]:
            io.type_char(ch)
        io.move_mouse(2060.0, 220.0)
        io.click("left")
        return self.result


def runner(target, library, display=None):
    display = display or FakeDisplay()
    return LiveRunner(lambda: (display, target), library, sleep=lambda s: None), display


def wait_end(r):
    end = time.time() + 3
    while time.time() < end:
        st = r.state()
        if st and st["status"] != "running":
            return st
        time.sleep(0.005)
    raise AssertionError("任务没有结束")


def names(st):
    return [s["name"] for s in st["steps"]]


def test_no_flow_builds_records_and_saves():
    t, lib = FakeTarget(), FakeLibrary()
    r, d = runner(t, lib)
    r.start("打开计算器算一下 1+1")
    st = wait_end(r)
    assert st["status"] == "done" and st["result"] == "2" and st["flow_id"]
    assert names(st)[0] == "没有现成流程，要新建"
    assert "新建流程「计算器算术」" in names(st) and names(st)[-1] == "保存流程"
    assert t.pressed == ["全部清除", "字:1", "字:+", "字:1", "等于"]
    # 存下来的是固定步骤 + 变量，不是这次的 1+1
    assert lib.saved[3] == [("按 AC", "", True), ("输入 {算式}", "{算式}", False), ("按 =", "", True)]
    assert t.closed and d.stopped


def test_existing_flow_is_reused_by_filling_the_variable():
    t, lib = FakeTarget(shown="96"), FakeLibrary(existing="calculator/flows/x.yaml")
    r, _ = runner(t, lib)
    r.start("再算一下 12×8")
    st = wait_end(r)
    assert st["status"] == "done" and st["result"] == "96"
    assert names(st)[0] == "找到现成流程「计算器算术」"
    assert "保存流程" not in names(st) and lib.saved is None
    assert lib.replayed[1] == {"算式": "12×8"}
    assert names(st)[3:6] == ["按 AC", "输入 12×8", "按 ="]  # 一步里打很多字，只算一步
    assert "没有用模型" in st["note"]


def test_wrong_result_never_saves_a_flow():
    t, lib = FakeTarget(shown="3"), FakeLibrary()
    r, d = runner(t, lib)
    r.start("1+1")
    st = wait_end(r)
    assert st["status"] == "failed" and "3" in st["error"] and st["hint"]
    assert lib.saved is None and t.closed and d.stopped


def test_replay_failure_says_so():
    t, lib = FakeTarget(), FakeLibrary(existing="x")
    lib.result = ("failed", "目标没找到")
    r, _ = runner(t, lib)
    r.start("1+1")
    st = wait_end(r)
    assert st["status"] == "failed" and "目标没找到" in st["error"]


def test_instruction_it_cannot_do_says_what_it_can():
    t, lib = FakeTarget(), FakeLibrary()
    r, _ = runner(t, lib)
    r.start("打开淘宝搜手机")
    st = wait_end(r)
    assert st["status"] == "failed" and "还没接模型" in st["error"] and "1+1" in st["hint"]
    assert not t.pressed


def test_open_error_says_what_to_do():
    r, d = runner(FakeTarget(open_error=LiveError("计算器已经开着了", "先关掉计算器")), FakeLibrary())
    r.start("1+1")
    st = wait_end(r)
    assert st["error"] == "计算器已经开着了" and st["hint"] == "先关掉计算器" and d.stopped


def test_cancel_stops_and_cleans_up():
    hold = threading.Event()
    t = FakeTarget(hold=hold)
    r, d = runner(t, FakeLibrary())
    r.start("1+1")
    end = time.time() + 2
    while time.time() < end and "按 AC" not in names(r.state()):
        time.sleep(0.005)
    assert r.cancel()
    hold.set()
    st = wait_end(r)
    assert st["status"] == "stopped" and t.closed and d.stopped
    assert not r.cancel()


def test_steps_grow_as_they_happen():
    hold = threading.Event()
    r, _ = runner(FakeTarget(hold=hold), FakeLibrary())
    r.start("1+1")
    end = time.time() + 2
    while time.time() < end and "按 AC" not in names(r.state()):
        time.sleep(0.005)
    assert "保存流程" not in names(r.state())  # 后面的还没有
    hold.set()
    wait_end(r)


def test_only_one_run_at_a_time():
    hold = threading.Event()
    r, _ = runner(FakeTarget(hold=hold), FakeLibrary())
    r.start("1+1")
    with pytest.raises(LiveBusy):
        r.start("2+2")
    hold.set()
    wait_end(r)


def test_unsupported_platform_says_so():
    with pytest.raises(LiveError, match="还不能直播"):
        LiveRunner(None).start("1+1")


def test_parse_and_keys():
    assert parse_sum("打开计算器算一下 1 + 1") == ("1", "+", "1")
    assert parse_sum("12×8") == ("12", "×", "8")
    assert parse_sum("打开淘宝") is None


def test_result_compares_as_numbers():
    assert same_number("2", expected("1", "+", "1"))
    assert same_number("0.333333333", expected("1", "÷", "3"))
    assert not same_number("3", expected("1", "+", "1"))
    assert not same_number("错误", expected("1", "÷", "0"))


def test_background_io_never_pretends():
    t = FakeTarget()
    aims, presses = [], []
    io = BackgroundIO(t, lambda x, y: aims.append((x, y)), lambda: presses.append(1), sleep=lambda s: None)
    io.move_mouse(5, 6)
    io.click("left")
    assert aims == [(5, 6)] and presses == [1] and t.pressed == [(5, 6)]
    io.type_char("7")
    assert t.pressed[-1] == "字:7"
    with pytest.raises(CalibrationError):
        io.click("right")
    with pytest.raises(CalibrationError):
        io.press_combo("cmd+a")
