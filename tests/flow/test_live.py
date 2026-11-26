"""助手的任务：先找能复用的流程，有就换数字回放，没有才新建、边做边录。收尾一定干净。"""

from __future__ import annotations

import json
import os
import sys
import threading
import time

import numpy as np
import pytest

from cyber_worker.flow import live as live_module
from cyber_worker.flow.io.base import CalibrationError, WindowGeometry
from cyber_worker.flow.live import (
    BackgroundIO,
    LiveBusy,
    LiveError,
    LiveRunner,
    Recorded,
    _Recording,
    expected,
    just_moves,
    off_screen,
    parse_sum,
    relocated,
    remember_viewed,
    said_names,
    same_number,
    target_moved,
    typed_stale,
    typed_unseen,
    unseen_numbers,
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
        self.ops, self.ran, self.run_result, self.back = (), None, ("ok", ""), {}
        self.discarded, self.replays = None, []

    def find(self, name):
        return self.existing

    def save_built(self, name, app, geo, reference, anchor, steps, variables=("算式",), description=""):
        self.saved = (name, app, anchor, [(s.label, s.text, s.crop is not None) for s in steps])
        self.saved_variables, self.saved_key = variables, [s.key for s in steps]
        return "calculator/flows/x.yaml"

    def operations(self):
        return list(self.ops)

    def backstage(self, name):
        return self.back.get(name)

    def discard(self, flow_id):
        self.discarded = flow_id

    def note_replay(self, flow_id, ok):
        self.replays.append(ok)

    def run_flow(self, name, inputs, cancelled):
        self.ran = (name, inputs)
        return self.run_result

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
        if st and st["status"] != "running":  # 问了用户（waiting）也算走到头了：这一步在等人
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
    with pytest.raises(LiveError, match="还不能动手"):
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


def _typed(st):
    return [s["typed"] for s in st["steps"] if s["typed"]]


def test_replay_tells_the_page_each_typed_char():
    """页面靠 typed 变长放键盘声、画标签：回放时要一个字一个字地告诉它，且字真的打出去了才算。"""
    r, _ = runner(FakeTarget(shown="2"), FakeLibrary(existing="calculator/flows/x.yaml"))
    r.start("算一下 1+1")
    assert _typed(wait_end(r)) == ["1+1"]


def test_building_a_flow_tells_the_page_each_typed_char_too():
    r, _ = runner(FakeTarget(shown="2"), FakeLibrary())
    r.start("算一下 1+1")
    assert _typed(wait_end(r)) == ["1+1"]


def test_typed_char_is_reported_after_it_is_really_typed():
    t, seen = FakeTarget(), []
    io = BackgroundIO(t, lambda x, y: None, lambda: None, lambda ch: seen.append((ch, list(t.pressed))), sleep=lambda s: None)
    io.type_char("1")
    assert seen == [("1", ["字:1"])]


# ---------- 模型一步一步操作 ----------
class FakeDriver:
    def __init__(self, page=(("e1", "1"), ("e2", "加"))):
        self.page, self.calls, self.closed, self.fail_on = list(page), [], False, {}
        self.note, self.wrong = "", None

    def open(self, target):
        self.calls.append(("open", target))
        if target == "坏的":
            raise LiveError("打不开")

    size = (100.0, 100.0)

    def move_to(self, x, y):
        self.__dict__.setdefault("moves", []).append((x, y))
        return (x, y, *self.size)

    def frame(self):
        return None

    def resize(self, w, h):
        self.size = (w, h)
        return (0.0, 0.0, w, h)

    def elements(self):
        return list(self.page)

    def screen_note(self):
        return self.note

    def find(self, text):
        self.calls.append(("find", text))
        return sum(text in t for _, t in self.page)

    def read_back(self, text):
        return self.wrong

    def rect(self, ref):
        return (2000.0, 100.0, 20.0, 20.0)

    def click(self, ref):
        self.calls.append(("click", ref))
        if ref in self.fail_on:
            raise LiveError(self.fail_on[ref])
        self.page.append((f"r{len(self.page)}", "变了"))

    def type_char(self, ch):
        self.calls.append(("type", ch))

    def press_key(self, key):
        self.calls.append(("key", key))

    def tap(self, key):
        self.calls.append(("tap", key))

    def scroll(self, direction, amount=5, ref=None):
        self.calls.append(("scroll", direction, amount, ref))
        self.page.append(("s", "滚了"))

    def click_with(self, ref, button, count, hold, modifiers):
        self.calls.append(("click_with", ref, button, count, hold, modifiers))
        self.page.append((f"c{len(self.page)}", "点了"))

    def hover(self, ref):
        self.calls.append(("hover", ref))
        self.page.append(("h", "提示"))

    def drag(self, ref, to):
        self.calls.append(("drag", ref, to))
        self.page.append(("g", "拖了"))

    def app_name(self):
        return "测试程序"

    def geometry(self):
        return WindowGeometry(2000.0, 100.0, 100.0, 100.0, scale=1.0, handle=7)

    def capture(self):
        return np.zeros((100, 100, 3), np.uint8)

    def press_at(self, x, y):
        self.calls.append(("press_at", x, y))

    def close(self):
        self.closed = True

    def drop_strays(self):
        self.strays_dropped = getattr(self, "strays_dropped", 0) + 1


class D:
    def __init__(self, tool, reply="", **args):
        self.tool, self.args, self.think, self.reply = tool, args, "想了一下", reply


def agent_runner(answers, driver=None, library=None):
    driver = driver or FakeDriver()
    display = FakeDisplay()
    asked = []
    queue = list(answers)

    def plan(task, building, variables, done, screen, operations=(), history=(), steers=(), persona="", note="",
             viewed=(), groups=None, fresh=frozenset(), thoughts=(), new_words=(), jobs=(), notices=(), goal="", parts=(),
             tried=()):
        asked.append({"building": building, "done": done, "screen": screen, "operations": operations, "history": history,
                      "steers": steers, "persona": persona, "note": note, "thoughts": thoughts, "new_words": new_words,
                      "jobs": jobs, "notices": notices, "tried": tried})
        return queue.pop(0) if queue else D("finish", result="完")

    r = LiveRunner(lambda: (display, FakeTarget()), library or FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, driver), plan=plan)
    return r, driver, display, asked


def test_agent_walks_step_by_step_and_tells_the_model_what_happened():
    r, driver, display, asked = agent_runner([
        D("create_flow", name="算一下", inputs={"式子": "1加"}), D("open", target="计算器"),
        D("click", target="e1"), D("type", text="{式子}"), D("save_flow"), D("finish", result="等于 2")])
    r.start("用计算器算点东西")
    st = wait_end(r)
    assert st["status"] == "done" and st["note"] == "等于 2"
    assert [c[0] for c in driver.calls] == ["open", "click", "type", "type"]
    assert asked[0]["screen"] == () and asked[2]["screen"][0] == ("e1", "1")
    assert asked[3]["done"][-1] == "点击 e1（1）（新出现：变了）"  # 点完画面上新出现的字跟在后面
    assert [s["typed"] for s in st["steps"] if s["typed"]] == ["1加"]
    assert driver.closed and display.stopped


def test_with_effects_on_the_cursor_glides_and_the_press_waits_for_it():
    """开着「显示操作效果」：页面拿到光标游过去的路线，按下去之前等的正好是游过去的时间。"""
    slept = []
    display, driver = FakeDisplay(), FakeDriver()
    driver.rect = {"e1": (2000.0, 100.0, 20.0, 20.0), "e2": (2600.0, 700.0, 20.0, 20.0)}.get
    queue = [D("open", target="计算器"), D("click", target="e1"), D("click", target="e2")]
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=slept.append, agent=lambda: (display, driver),
                   plan=lambda *a, **k: queue.pop(0) if queue else D("finish", result="完"), motion=lambda: True)
    r.start("做点事")
    st = wait_end(r)
    clicks = [s for s in st["steps"] if s["glide"]]
    assert len(clicks) == 2
    for s in clicks:
        x, y, t = s["glide"][-1]
        assert (x, y) == pytest.approx(s["at"], abs=1e-6) and t > 0.3
        assert any(abs(w - t) < 0.01 for w in slept)  # 等到光标游到了才按
    assert clicks[1]["glide"][0][:2] == pytest.approx(clicks[0]["at"], abs=1e-6)  # 接着上一次的位置游


def test_with_effects_off_there_is_no_glide():
    r, _, _, _ = agent_runner([D("open", target="计算器"), D("click", target="e1")])
    r.start("做点事")
    st = wait_end(r)
    assert all(s["glide"] is None for s in st["steps"])


def test_failed_step_stays_visible_and_the_model_tries_another_way():
    driver = FakeDriver()
    driver.fail_on["e1"] = "按不下去"
    r, _, _, asked = agent_runner([D("open", target="计算器"), D("click", target="e1"), D("click", target="e2")], driver)
    r.start("做点事")
    st = wait_end(r)
    assert st["status"] == "done" and [s["failed"] for s in st["steps"] if s["name"].startswith("点")] == [True, False]
    assert any("失败：按不下去" in x for x in asked[2]["done"])


def test_no_change_on_screen_is_reported_to_the_model():
    driver = FakeDriver()
    driver.click = lambda ref: None
    r, _, _, asked = agent_runner([D("open", target="计算器"), D("click", target="e1")], driver)
    r.start("做点事")
    wait_end(r)
    assert asked[2]["done"][-1].endswith("（画面没有变化）")


def test_same_answer_gets_a_nudge_then_a_stop():
    r, driver, _, asked = agent_runner([D("open", target="计算器"), *[D("click", target="e1")] * 12])
    r.start("做点事")
    st = wait_end(r)
    assert st["status"] == "failed" and "没有进展" in st["error"]
    assert driver.closed and driver.calls.count(("click", "e1")) == 8  # 第 9 次才叫停
    assert any("提醒" in x for x in asked[-1]["done"])  # 先提醒过


def test_steps_are_capped_whatever_the_model_says():
    answers = [D("open", target="计算器"), *[D("click", target=f"x{i}") for i in range(80)]]
    r, driver, _, _ = agent_runner(answers)
    r.start("做点事")
    st = wait_end(r)
    assert st["status"] == "failed" and "步还没做完" in st["error"] and driver.closed


def test_no_answer_from_the_model_does_nothing():
    display = FakeDisplay()
    r = LiveRunner(None, FakeLibrary(), sleep=lambda s: None, agent=lambda: (display, FakeDriver()),
                   plan=lambda *a, **k: None)
    r._make = lambda: (display, FakeTarget())
    r.start("做点事")
    st = wait_end(r)
    # 没有回答就不动手：不开程序、不出直播窗（「做点事」认不出要动手，虚拟屏也不先建）
    assert st["status"] == "failed" and "能做的下一步" in st["error"] and not display.stopped and not st["live"]


def test_the_display_is_ready_before_the_model_decides_to_open_a_program():
    started = []
    display = FakeDisplay()
    real = display.start
    display.start = lambda: (started.append(len(asked)), real())[1]
    r, _, _, asked = agent_runner([D("open", target="计算器"), D("finish", result="开好了")])
    r._agent_tools = lambda: (display, FakeDriver())
    r.start("打开计算器")
    st = wait_end(r)
    assert st["status"] == "done" and len(started) == 1 and display.stopped  # 先建好、只建一次、收尾关掉


def test_question_ends_without_opening_a_display():
    r, _, display, _ = agent_runner([D("ask_user", question="要搜什么？")])
    r.start("帮我搜一下")
    st = wait_end(r)
    assert st["note"] == "要搜什么？" and not display.stopped and st["steps"] == []


def test_opening_failure_goes_back_to_the_model():
    r, _, _, asked = agent_runner([D("open", target="坏的"), D("fail", reason="打不开，没办法")])
    r.start("打开坏的")
    st = wait_end(r)
    assert st["status"] == "failed" and st["error"] == "打不开，没办法"
    assert "失败：打不开" in asked[1]["done"][-1]


def test_display_only_counts_as_live_once_it_is_really_open():
    r, _, _, _ = agent_runner([D("finish", result="你好")])
    r.start("你好")
    st = wait_end(r)
    assert st["live"] is False  # 只是聊天：不开虚拟屏

    r, _, _, _ = agent_runner([D("open", target="计算器"), D("finish", result="好了")])
    r.start("打开计算器")
    assert wait_end(r)["live"] is True


def test_agent_looks_for_existing_flows_first_and_reuses_one():
    lib = FakeLibrary()
    lib.ops = ("群里发消息",)
    r, driver, _display, asked = agent_runner(
        [D("reuse_flow", flow="群里发消息", inputs={"消息内容": "好"}), D("finish", result="发好了")], library=lib)
    r.start("在家庭群说好")
    st = wait_end(r)
    assert st["steps"][0]["name"] == "找到能用的流程「群里发消息」"
    assert asked[0]["operations"] == ("群里发消息",)
    assert lib.ran == ("群里发消息", {"消息内容": "好"})
    assert "回放流程「群里发消息」（消息内容=好）：做完了" in asked[1]["done"][-1]
    assert st["live"] is False and driver.calls == []  # 回放不用开虚拟屏


def test_failed_replay_goes_back_to_the_model():
    lib = FakeLibrary()
    lib.run_result = ("failed", "窗口没开")
    r, _, _, asked = agent_runner([D("reuse_flow", flow="x", inputs={}), D("fail", reason="开不了")], library=lib)
    r.start("做点事")
    st = wait_end(r)
    assert st["steps"][1]["failed"] and "失败：窗口没开" in asked[1]["done"][-1]


def test_next_message_remembers_the_conversation():
    r, _, _, asked = agent_runner([D("finish", result="等于 2"), D("finish", result="等于 3")])
    r.start("算 1+1")
    wait_end(r)
    r.start("再加一")
    wait_end(r)
    assert asked[1]["history"] == (("算 1+1", "等于 2"),)


def test_new_flow_is_really_saved_with_the_steps_that_worked():
    """新建的流程真的存下来：只存起作用的步骤，用到的变量才算变量。"""
    lib = FakeLibrary()
    driver = FakeDriver()
    driver.fail_on["e2"] = "按不下去"
    r, _, _, asked = agent_runner([
        D("create_flow", name="写点字", inputs={"内容": "你好", "没用上": "x"}, description="写一句话"),
        D("open", target="记事本"), D("click", target="e2"), D("click", target="e1"), D("type", text="{内容}"),
        D("press_key", key="Enter"), D("save_flow"), D("finish", result="写好了")], driver, lib)
    original = driver.press_key

    def press(key):
        original(key)
        driver.page.append(("k", "换行了"))

    driver.press_key, driver.type_char = press, lambda ch: driver.page.append((f"t{len(driver.page)}", ch))
    r.start("写一句你好")
    st = wait_end(r)
    assert st["status"] == "done"
    name, app, anchor, steps = lib.saved
    assert (name, app) == ("写点字", "测试程序") and anchor == (0.0, 0.0, 100.0, 28.0)
    assert [s[0] for s in steps] == ["点「1」", "输入 {内容}", "按 Enter"]  # 按不下去的 e2 没存
    assert lib.saved_variables == ("内容",) and lib.saved_key == ["", "", "enter"]
    assert any(x.startswith("保存流程「写点字」：存好了") for x in asked[-1]["done"])


def test_steps_that_changed_nothing_are_not_saved():
    lib, driver = FakeLibrary(), FakeDriver()
    driver.click = lambda ref: None
    r, _, _, _ = agent_runner([D("create_flow", name="x", inputs={}), D("open", target="y"), D("click", target="e1"),
                               D("save_flow"), D("fail", reason="没东西")], driver, lib)
    r.start("做点事")
    wait_end(r)
    assert lib.saved is None  # 一步都没起作用：不存空流程


def test_a_submit_click_is_saved_even_when_nothing_visible_changed():
    lib, driver = FakeLibrary(), FakeDriver(page=(("e1", "注册"), ("e2", "用户名")))
    driver.click = lambda ref: None  # 注册成功也没有提示
    r, _, _, _ = agent_runner([D("create_flow", name="x", inputs={}), D("open", target="y"), D("click", target="e1"),
                               D("save_flow"), D("finish", result="好")], driver, lib)
    r.start("注册")
    wait_end(r)
    assert lib.saved and [s[0] for s in lib.saved[3]] == ["点「注册」"]


def test_flow_the_assistant_built_replays_backstage_without_the_model():
    lib, driver = FakeLibrary(), FakeDriver()
    lib.ops, lib.back = ("写点字",), {"写点字": ("x/flows/写点字.yaml", "记事本")}
    lib.replay = lambda flow_id, variables, io, gate: (io.move_mouse(2030.0, 120.0), io.click("left"), io.type_char("好"),
                                                       io.press_combo("enter"), ("ok", ""))[-1]
    driver.press_at = lambda x, y: driver.calls.append(("press_at", x, y))
    r, _, _display, asked = agent_runner([D("reuse_flow", flow="写点字", inputs={"内容": "好"}), D("finish", result="写好了")],
                                        driver, lib)
    r.start("写一句好")
    st = wait_end(r)
    assert st["live"] is True and lib.ran is None  # 没走真实鼠标
    assert ("open", "记事本") in driver.calls and ("press_at", 2030.0, 120.0) in driver.calls and ("key", "enter") in driver.calls
    assert "输入 {算式}" in [s["name"] for s in st["steps"]]
    assert asked[1]["screen"]  # 回放完模型看得到画面，才能说结果


def test_answer_to_a_question_and_interjection_reach_the_model():
    r, _, _, asked = agent_runner([D("ask_user", question="算什么？"), D("open", target="计算器"), D("finish", result="好")])
    r.say("帮我算一下")
    assert wait_end(r)["status"] == "waiting"
    assert r.say("1 加 1")[1] is True
    end = time.time() + 3
    while r.state()["status"] != "done" and time.time() < end:
        time.sleep(0.01)
    assert r.state()["status"] == "done"
    assert asked[1]["steers"] == ("1 加 1",) and "用户回答：1 加 1" in asked[1]["done"][-1]
    assert (r.state()["told"], r.state()["heard"]) == (1, 1)
    talk = r.state()["talk"][0]
    assert talk["heard"] and talk["answer"]  # 回答它问的问题：照常进聊天框，不走气泡
    assert talk["q"] == "算什么？"  # 答的哪个问题也记着：刷新、在别处回答，页面照记录画「问题 → 回答」


def test_answer_with_a_number_never_read_goes_back_once():
    r, _, _, asked = agent_runner([D("finish", result="结果是 999"), D("finish", result="我确认不了")])
    r.start("算一下")
    st = wait_end(r)
    assert st["note"] == "我确认不了" and "999" in asked[1]["done"][-1]


def test_number_that_was_read_passes():
    assert unseen_numbers("等于 96，一共 1,200", ["显示：96", "1200 件"]) == []
    assert unseen_numbers("等于 96", ["显示：95"]) == ["96"]


def test_list_ordinals_are_not_read_numbers():
    answer = "1. glimshe：估值要崩\n14、torginus：门槛低\n第 17 条 ozgrakkurt\n3.14 和 12:30"
    assert unseen_numbers(answer, ["12:30"]) == ["3.14"]


def _scripted(answers):
    left = list(answers)
    return lambda *a, **k: left.pop(0) if left else D("finish", result="完")


def test_flow_of_a_run_that_did_not_succeed_is_dropped():
    lib, driver = FakeLibrary(), FakeDriver()
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), lib, sleep=lambda s: None, agent=lambda: (FakeDisplay(), driver),
                   plan=_scripted([D("create_flow", name="x", inputs={}), D("open", target="y"), D("click", target="e1"),
                                   D("save_flow"), D("finish", result="其实没做成")]), judge=lambda g, a: "not_possible")
    r.start("做点事")
    wait_end(r)
    assert lib.discarded == "calculator/flows/x.yaml"


def test_memory_only_learns_from_what_the_user_said():
    heard = []
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (FakeDisplay(), FakeDriver()), plan=_scripted([D("finish", result="好")]), learn=heard.append,
                   quiet=0)
    r.start("以后叫我老张")
    wait_end(r)
    end = time.time() + 1
    while not heard and time.time() < end:
        time.sleep(0.01)
    assert heard == [["以后叫我老张"]]


def test_stopping_says_what_was_done():
    hold, go = threading.Event(), threading.Event()
    answers = [D("create_flow", name="算一下", inputs={})]

    def plan(task, *a, **k):
        if answers:
            return answers.pop()
        hold.set()
        go.wait(2)
        return D("finish", result="好")

    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (FakeDisplay(), FakeDriver()), plan=plan)
    r.start("做点事")
    hold.wait(2)
    r.cancel()
    go.set()
    st = wait_end(r)
    assert st["status"] == "stopped" and "新建流程「算一下」" in st["note"]


def test_asking_the_same_question_again_ends_instead_of_nagging():
    r, _, _, _asked = agent_runner([D("ask_user", question="在哪个群？"), D("ask_user", question="在哪个群？")])
    r.say("帮我回一下张三")
    assert wait_end(r)["status"] == "waiting"
    r.say("你看着回")
    end = time.time() + 3
    while r.state()["status"] in ("running", "waiting") and time.time() < end:
        time.sleep(0.01)
    st = r.state()
    assert st["status"] == "done" and "先放下了" in st["note"]


def test_failed_step_says_why_on_the_chain():
    r, _, _, _ = agent_runner([D("open", target="坏的"), D("fail", reason="开不了")])
    r.start("做点事")
    st = wait_end(r)
    assert st["steps"][0]["failed"] and st["steps"][0]["think"] == "打不开"


def test_text_in_the_box_stays_out_of_the_step_name():
    lib, driver = FakeLibrary(), FakeDriver(page=(("e1", "输入框：banana"),))
    answers = [D("create_flow", name="查", inputs={}), D("open", target="字典"), D("click", target="e1"),
               D("save_flow"), D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("查")
    wait_end(r)
    assert lib.saved[3][0][0] == "点「输入框」"


def test_input_box_is_saved_by_position_not_by_image():
    """真跑发现的：输入框里的字每次不同，按图找不到，回放第一步就失败。"""
    lib, driver = FakeLibrary(), FakeDriver(page=(("e1", "输入框："), ("e2", "保存")))
    answers = [D("create_flow", name="写字", inputs={"内容": "好"}), D("open", target="记事本"), D("click", target="e1"),
               D("click", target="e2"), D("save_flow"), D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("写一句好")
    wait_end(r)
    assert [(s[0], s[2]) for s in lib.saved[3]] == [("点「输入框」", False), ("点「保存」", True)]  # 第二项：有没有按图


def test_user_changing_the_content_midway_updates_what_is_typed():
    driver = FakeDriver()
    typed = []
    driver.type_char = typed.append
    answers = [D("create_flow", name="写字", inputs={"内容": "周五"}), D("open", target="记事本"),
               D("type", text="{内容}", inputs={"内容": "周六"}), D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver)
    r.start("写周五")
    wait_end(r)
    assert "".join(typed) == "周六"


def test_only_opening_a_program_is_not_a_failed_save():
    lib = FakeLibrary()
    answers = [D("create_flow", name="开", inputs={}), D("open", target="时钟"), D("save_flow"), D("finish", result="开了")]
    r, _, _, _ = agent_runner(answers, library=lib)
    r.start("打开时钟")
    st = wait_end(r)
    assert lib.saved is None and not any(s["failed"] for s in st["steps"])


def test_outcome_is_judged_against_what_the_user_changed_it_to():
    goals = []
    lib, driver = FakeLibrary(), FakeDriver()
    answers = [D("create_flow", name="x", inputs={}), D("open", target="y"), D("click", target="e1"), D("save_flow"),
               D("finish", result="写好了周六")]
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), lib, sleep=lambda s: None, agent=lambda: (FakeDisplay(), driver),
                   plan=_scripted(answers), judge=lambda g, a: goals.append(g) or "done")
    r.start("写周五")
    r.say("改成周六")
    wait_end(r)
    assert goals and "周五" in goals[0]


def test_nothing_is_operated_after_the_program_failed_to_open():
    """真跑发现的：字典已经开着、打开失败后，模型接着要输入，程序崩了。"""
    driver = FakeDriver()
    driver.open = lambda target: (_ for _ in ()).throw(LiveError("字典已经开着了"))
    driver.elements = lambda: (_ for _ in ()).throw(AssertionError("没打开不该看画面"))
    driver.type_char = lambda ch: (_ for _ in ()).throw(AssertionError("没打开不该输入"))
    answers = [D("open", target="字典"), D("type", text="apple"), D("fail", reason="字典开着，我不碰")]
    r, _, _, asked = agent_runner(answers, driver)
    r.start("查 apple")
    st = wait_end(r)
    assert st["status"] == "failed" and st["error"] == "字典开着，我不碰"
    assert "还没有打开任何程序" in asked[2]["done"][-1]


def test_anchor_is_a_part_that_stays_the_same_not_the_changing_title():
    """真跑发现的：字典的标题跟着查的词变，拿它核对页面，回放每次都对不上。这里用有纹理的真画面，别的测试是全黑的走不到。"""
    rng = np.random.default_rng(0)
    base = rng.integers(0, 255, (400, 600, 3), dtype=np.uint8)
    base[100:] = 255  # 下面是白的：没东西可认
    changed = base.copy()
    changed[:28] = rng.integers(0, 255, (28, 600, 3), dtype=np.uint8)  # 标题那一条变了

    class Shots(FakeDriver):
        def capture(self):
            return changed

    rec = _Recording()
    rec.geo, rec.reference = WindowGeometry(0.0, 0.0, 600.0, 400.0, scale=1.0, handle=1), base
    rec.steps.append(Recorded("点", base, (0.0, 0.0, 10.0, 10.0), base[:10, :10]))
    _x, y, w, h = rec.anchor(Shots())
    assert y >= 28 and w > 0 and h > 0  # 避开了变化的标题


def test_every_step_kind_from_recording_can_be_done_and_saved():
    """录制能录的步骤，助手都要会：滚动、双击、右键、长按、按住键点、悬停、拖动、组合键、等待、认字。"""
    lib, driver = FakeLibrary(), FakeDriver(page=(("e1", "文件"), ("e2", "回收站")))
    answers = [D("create_flow", name="x", inputs={}), D("open", target="访达"),
               D("scroll", direction="down", amount=3, target="e1"), D("click", target="e1", count=2),
               D("click", target="e1", button="right"), D("click", target="e1", hold=2),
               D("click", target="e1", modifiers=["cmd"]), D("hover", target="e1"), D("drag", target="e1", to="e2"),
               D("press_key", key="cmd+a"), D("wait", seconds=1), D("read"), D("save_flow"), D("finish", result="好")]
    display = FakeDisplay()
    left = list(answers)
    r = LiveRunner(lambda: (display, FakeTarget()), lib, sleep=lambda s: None, agent=lambda: (display, driver),
                   plan=lambda *a, **k: left.pop(0), read_text=lambda img: "画面上的字")
    original = driver.press_key
    driver.press_key = lambda key: (original(key), driver.page.append(("k", "按了")))
    r.start("做点事")
    st = wait_end(r)
    assert st["status"] == "done", st["error"]
    for call in (("scroll", "down", 3, "e1"), ("click_with", "e1", "left", 2, 0.0, ()), ("click_with", "e1", "right", 1, 0.0, ()),
                 ("click_with", "e1", "left", 1, 2.0, ()), ("click_with", "e1", "left", 1, 0.0, ("cmd",)),
                 ("hover", "e1"), ("drag", "e1", "e2"), ("key", "cmd+a")):
        assert call in driver.calls
    names = [s["name"] for s in st["steps"]]
    for name in ("滚动", "双击「文件」", "右键点「文件」", "长按「文件」", "cmd+点「文件」", "把鼠标停在「文件」",
                 "拖动「文件」到「回收站」", "等一下", "读画面上的字"):
        assert name in names
    assert len(lib.saved[3]) == 10


def test_replay_does_every_gesture_without_touching_the_real_mouse():
    calls = []

    class T(FakeTarget):
        def click_at(self, x, y, button="left", count=1, mods=()):
            calls.append(("click_at", button, count, mods))

        def scroll_at(self, x, y, dy, dx=0):
            calls.append(("scroll", dy, dx))

        def hover_at(self, x, y):
            calls.append(("hover",))

        def mouse_event(self, kind, x, y, button="left"):
            calls.append((kind, x, y))

    io = BackgroundIO(T(), lambda x, y: None, lambda: None, sleep=lambda s: None)
    io.move_mouse(10.0, 20.0)
    io.click("right")
    io.scroll(3)
    io.effect("hover", seconds=1)
    io.mouse_down()
    io.move_mouse(50.0, 60.0)
    io.mouse_up()
    io.key_down("cmd")
    io.move_mouse(70.0, 80.0)
    io.click("left")
    io.key_up("cmd")
    assert calls == [("click_at", "right", 1, ()), ("scroll", -3, 0), ("hover",), ("down", 10.0, 20.0), ("drag", 50.0, 60.0),
                     ("up", 50.0, 60.0), ("click_at", "left", 1, ("cmd",))]
    t = T()
    io = BackgroundIO(t, lambda x, y: None, lambda: None, sleep=lambda s: None)
    io.click("left")
    io.click("left")
    assert t.pressed and calls[-1] == ("click_at", "left", 2, ())  # 紧接着的第二下算双击


def test_batch_runs_in_one_answer_and_stops_at_a_failure():
    driver, typed = FakeDriver(page=(("e1", "输入框："), ("e2", "搜索"))), []
    driver.type_char = lambda ch: (typed.append(ch), driver.page.append((f"t{len(typed)}", ch)))
    driver.fail_on["e2"] = "按不下去"
    original = driver.press_key
    driver.press_key = lambda key: (original(key), driver.page.append(("k", "按了")))
    batch = D("steps", list=[{"tool": "click", "args": {"target": "e1"}}, {"tool": "type", "args": {"text": "好"}},
                             {"tool": "press_key", "args": {"key": "Enter"}}, {"tool": "click", "args": {"target": "e2"}},
                             {"tool": "press_key", "args": {"key": "Tab"}}])
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="记事本", inputs={}), batch, D("finish", result="好")], driver)
    r.start("写")
    st = wait_end(r)
    assert st["status"] == "done"
    assert len(asked) == 3  # 只问了三次模型
    assert typed == ["好"] and ("key", "Enter") in driver.calls and ("key", "Tab") not in driver.calls  # 失败后不再往下做
    assert ("open", "记事本") in driver.calls  # 新建后不用问就打开


def test_run_of_plain_keys_only_looks_at_the_last_one():
    driver = FakeDriver()
    keys = [{"tool": "press_key", "args": {"key": k}} for k in ("Right", "Right", "Down", "Enter", "cmd+a", "Up")]
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="游戏", inputs={}), D("steps", list=keys),
                                   D("finish", result="好")], driver)
    r.start("走")
    wait_end(r)
    sent = [c for c in driver.calls if c[0] in ("tap", "key")]
    # 回车和组合键要看结果，单独的 Up 没有下一下可连
    assert sent == [("tap", "Right"), ("tap", "Right"), ("key", "Down"), ("key", "Enter"), ("key", "cmd+a"), ("key", "Up")]
    assert len(asked) == 3


def test_a_note_stays_for_the_next_questions():
    driver = FakeDriver()
    noted = D("click", target="e1")
    noted.note = "第一页：大胡要退款"
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="记事本", inputs={}), noted, D("finish", result="好")], driver)
    r.start("看评论")
    wait_end(r)
    assert any("记下：第一页：大胡要退款" in str(q) for q in asked)


def tidied_runner(lib, keep, driver=None):
    driver = driver or FakeDriver()
    answers = [D("create_flow", name="写", app="记事本", inputs={}), D("click", target="e1"), D("click", target="e2"),
               D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r._tidy = keep
    return r


def test_only_steps_the_tidy_keeps_are_saved():
    lib, seen = FakeLibrary(), {}
    def keep(goal, labels, log):
        seen.update(goal=goal, labels=labels)
        return [2]
    r = tidied_runner(lib, keep)
    r.start("写")
    wait_end(r)
    assert seen["goal"] == "写" and len(seen["labels"]) == 2
    assert lib.saved and lib.saved[0] == "写" and len(lib.saved[3]) == 1


@pytest.mark.parametrize("answer", [[], None])  # 没值得存的、判断不了：都不存
def test_nothing_is_saved_without_a_kept_step(answer):
    lib = FakeLibrary()
    r = tidied_runner(lib, lambda *_: answer)
    r.start("写")
    st = wait_end(r)
    assert st["status"] == "done" and not lib.saved


def test_what_scrolled_away_is_still_remembered():
    viewed = {}
    remember_viewed(viewed, (("e1", "大胡：我要退款"), ("e2", "下一页"), ("e3", "x")))
    remember_viewed(viewed, (("e1", "阿南：在申请退款"), ("e2", "下一页")))
    assert off_screen(viewed, (("e1", "阿南：在申请退款"), ("e2", "下一页"))) == ("大胡：我要退款",)


def test_too_much_viewed_keeps_the_newest(monkeypatch):
    monkeypatch.setattr(sys.modules[off_screen.__module__], "VIEWED_MAX", 5)
    viewed = dict.fromkeys(["旧的内容很长很长", "新的", "最新"])
    assert off_screen(viewed, ()) == ("新的", "最新")


def test_replay_that_stops_before_sending_hands_the_send_back():
    lib, driver = FakeLibrary(), FakeDriver()
    lib.result = ("held", "")
    lib.backstage = lambda name: ("f1", "朋友圈")
    answers = [D("reuse_flow", flow="评论", inputs={"算式": "好"}), D("finish", result="好")]
    r, _, _, asked = agent_runner(answers, driver, lib)
    r.start("评论张三：好")
    wait_end(r)
    told = asked[-1]["done"]
    assert any("发送前停下了，还没发" in x for x in told) and not any("做完了" in x for x in told)


def test_a_button_that_repeats_on_every_row_ends_the_fixed_path():
    shot = np.zeros((100, 200, 3), np.uint8)
    for top in (10, 60):  # 两行一样的按钮
        shot[top:top + 20, 20:60] = 200
        shot[top + 5:top + 15, 30:50] = 50
    rec = _Recording()
    rec.geo = WindowGeometry(0, 0, 200, 100, scale=1.0)
    rec.steps.append(Recorded("点「打开」", shot))
    rec.click("点「加入购物车」", shot, (20, 10, 40, 20))
    rec.click("点「去结算」", shot, (0, 0, 10, 10))
    assert rec.steps[1].lookalike and [s.label for s in rec.fixed({})] == ["点「打开」"]


def test_a_program_that_quits_after_a_click_is_not_clicked_again():
    driver = FakeDriver()
    driver.gone = lambda: ("click", "e1") in driver.calls
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="记事本", inputs={}), D("click", target="e1"),
                                   D("finish", result="好")], driver)
    r.start("保存")
    wait_end(r)
    assert any("程序就退出了" in x for x in asked[-1]["done"])


def test_a_scroll_that_moves_nothing_says_the_end_is_reached():
    driver = FakeDriver()
    driver.scroll = lambda *a, **k: driver.calls.append(("scroll",))  # 滚不动
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="记事本", inputs={}), D("scroll", direction="down"),
                                   D("finish", result="好")], driver)
    r.start("看完")
    wait_end(r)
    assert any("到头了" in x for x in asked[-1]["done"])


def test_route_presses_the_whole_way_in_one_go():
    driver = FakeDriver(page=(("e1", "第0行： 口 口 果"), ("e2", "第1行： 头 墙 口")))
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="游戏", inputs={}),
                                   D("route", to="果", me="头", avoid=["墙"]), D("finish", result="好")], driver)
    r.start("吃果子")
    wait_end(r)
    sent = [c for c in driver.calls if c[0] in ("tap", "key")]
    assert sent == [("tap", "Up"), ("tap", "Right"), ("key", "Right")] and len(asked) == 3
    assert any("走到「果」：按了 Up Right Right" in x for x in asked[-1]["done"])


def test_read_all_opens_folds_then_scrolls_to_the_end():
    driver = FakeDriver(page=[("e1", "一楼：好"), ("e2", "共 2 条回复，点击查看")])
    def click(ref):
        driver.calls.append(("click", ref))
        if ref == "e2":
            driver.page[:] = [("e1", "一楼：好"), ("e3", "回复：我要退款"), ("e4", "收起")]
    driver.click = click
    driver.scroll = lambda *a, **k: driver.calls.append(("scroll",))  # 滚不动：到头了
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="社区", inputs={}), D("read_all"),
                                   D("finish", result="好")], driver)
    r.start("看完全部评论")
    wait_end(r)
    told = asked[-1]
    assert ("click", "e2") in driver.calls and ("click", "e4") not in driver.calls  # 收起不点
    assert any("到头了" in x for x in told["done"]) and "回复：我要退款" in str(told)


def test_a_stated_total_must_match_what_read_all_counted():
    page = [(f"e{i}", f"{i}楼：评论{i}") for i in range(40)]
    driver = FakeDriver(page=page)
    driver.scroll = lambda *a, **k: driver.calls.append(("scroll",))
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="社区", inputs={}), D("read_all"),
                                   D("finish", result="全部 12 条评论都看了"), D("finish", result="找到 2 条")], driver)
    r.start("看完全部评论")
    wait_end(r)
    assert any("一共读到 40 段" in x for x in asked[-1]["done"])
    assert any("一共 12" in x and "40 段" in x for x in asked[-1]["done"])


def test_read_all_keeps_each_entry_together():
    from cyber_worker.flow.live import _entries
    seen = {"e1": "3楼 甲一", "e2": "我要退款", "e3": "4楼 老陈", "e4": "太真实了"}
    assert _entries(seen, {"e1": 1, "e2": 1, "e3": 2, "e4": 2}) == [("e1", "3楼 甲一 | 我要退款"), ("e3", "4楼 老陈 | 太真实了")]


def test_a_send_waits_when_the_user_just_said_something():
    driver = FakeDriver(page=(("e1", "输入框："), ("e2", "发表")))
    batch = D("steps", list=[{"tool": "click", "args": {"target": "e1"}}, {"tool": "type", "args": {"text": "今天天气真好"}},
                             {"tool": "click", "args": {"target": "e2"}}])
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="朋友圈", inputs={}), batch, D("finish", result="好")], driver)
    original = driver.type_char
    driver.type_char = lambda ch: (original(ch), r._inbox.put("等一下，改成：今天下雨了") if ch == "好" else None)
    r.start("发一条：今天天气真好")
    wait_end(r)
    assert ("click", "e2") not in driver.calls  # 没发出去
    assert any("用户又说了话" in x for x in asked[-1]["done"]) and "今天下雨了" in str(asked[-1])


def test_a_number_never_seen_is_not_typed_without_a_second_look():
    driver = FakeDriver(page=(("e1", "订单状态：已发货，单号 SF778899"), ("e2", "输入框：")))
    made_up = D("steps", list=[{"tool": "click", "args": {"target": "e2"}}, {"tool": "type", "args": {"text": "SO-2024-0001"}}])
    right = D("type", text="SF778899")
    plan = [D("create_flow", name="x", app="便签", inputs={}), made_up, right, D("finish", result="写好了")]
    r, _, _, asked = agent_runner(plan, driver)
    r.start("把单号写进便签")
    wait_end(r)
    typed = "".join(c[1] for c in driver.calls if c[0] == "type")
    assert "SO-2024" not in typed and "SF778899" in typed
    assert any("2024" in x and "没有" in x for x in asked[2]["done"])


def test_typed_unseen_fills_in_variables():
    assert typed_unseen({"tool": "type", "args": {"text": "{单号}"}}, {"单号": "123456"}, ["随便"]) == ["123456"]
    assert typed_unseen({"tool": "type", "args": {"text": "{单号}"}}, {"单号": "123456"}, ["单号 123456"]) == []
    assert typed_unseen({"tool": "click", "args": {"target": "e1"}}, {}, []) == []


def test_finish_saves_the_flow_without_another_question():
    lib, driver = FakeLibrary(), FakeDriver()
    answers = [D("create_flow", name="写", app="记事本", inputs={}), D("click", target="e1"), D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("写")
    wait_end(r)
    assert lib.saved and lib.saved[0] == "写"


def test_fail_does_not_save():
    lib, driver = FakeLibrary(), FakeDriver()
    answers = [D("create_flow", name="写", app="记事本", inputs={}), D("click", target="e1"), D("fail", reason="不行")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("写")
    wait_end(r)
    assert lib.saved is None


def test_flow_keeps_only_the_fixed_path():
    """点到这次内容（搜索结果里的「外滩」）就不再存：下次内容不同，那一步回放不了，交给模型。"""
    lib = FakeLibrary()
    driver = FakeDriver(page=(("e1", "搜索"), ("e2", "外滩、上海市"), ("e3", "详情")))
    driver.type_char = lambda ch: driver.page.append(("t", ch))
    answers = [D("create_flow", name="搜地点", app="地图", inputs={"地点": "外滩"}), D("click", target="e1"),
               D("type", text="{地点}"), D("click", target="e2"), D("click", target="e3"), D("finish", result="到了")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("搜外滩")
    wait_end(r)
    assert [s[0] for s in lib.saved[3]] == ["点「搜索」", "输入 {地点}"]


def test_model_continues_from_the_screen_after_a_replay_stops_midway():
    lib, driver = FakeLibrary(), FakeDriver()
    lib.back = {"搜": ("x.yaml", "地图")}
    lib.replay = lambda flow_id, variables, io, gate: ("failed", "第 3 步没找到")
    answers = [D("reuse_flow", flow="搜", inputs={"内容": "好"}), D("click", target="e1"), D("finish", result="好")]
    r, _, _, asked = agent_runner(answers, driver, lib)
    r.start("搜好")
    st = wait_end(r)
    assert st["status"] == "done" and ("click", "e1") in driver.calls
    assert "接着做" in asked[1]["done"][-1] and asked[1]["screen"]



# ---------- 动手前核对、不重复 ----------
def _built(*steps):
    return [D("create_flow", name="试试"), D("open", target="程序"), *steps]


def test_batch_refuses_a_ref_whose_control_changed_under_it():
    """第一步弹了窗，后面的编号要么还是原来的控件，要么就停：绝不能点到别的东西。"""

    class Shifting(FakeDriver):
        def click(self, ref):
            self.calls.append(("click", ref))
            self.page = [("e9", "弹窗"), ("e1", "取消"), ("e2", "别的东西")]

    driver = Shifting(page=(("e1", "打开"), ("e2", "发送")))
    r, driver, _, asked = agent_runner(_built(
        D("steps", list=[{"tool": "click", "args": {"target": "e1"}}, {"tool": "click", "args": {"target": "e2"}}])), driver)
    r.start("试试")
    wait_end(r)
    assert ("click", "e2") not in driver.calls
    assert any("界面变了" in x and "别的东西" in x for x in asked[-1]["done"])


def test_control_that_only_changed_state_is_still_the_same_one():
    assert target_moved({"target": "e1"}, {"e1": "开启通知（没选）"}, {"e1": "开启通知（已选）"}) == ""
    assert target_moved({"target": "e2"}, {"e2": "输入框：旧"}, {"e2": "输入框（已选中）：新"}) == ""
    assert "已经不在" in target_moved({"target": "e3"}, {"e3": "保存"}, {})
    assert target_moved({"target": "保存"}, {"e3": "保存"}, {}) == ""  # 按字写的，到时候按字找


def test_a_redrawn_control_is_found_again_by_its_name():
    """棋盘、手牌每动一下就整个重画，编号全换：只有一个同名的就是它，一次多步不用停。"""
    planned = {"e1": "5行1列未开", "e2": "5行2列未开"}
    now = {"e9": "5行1列=1", "e10": "5行2列未开"}
    args, seen = relocated({"target": "e2"}, planned, now)
    assert args == {"target": "e10"} and target_moved(args, seen, now) == ""
    same = {"e9": "空", "e10": "空"}  # 同名的有两个：分不清，照旧不做
    args, seen = relocated({"target": "e2"}, {"e2": "空"}, same)
    assert args == {"target": "e2"} and "已经不在" in target_moved(args, seen, same)
    args, _ = relocated({"target": "e1"}, {"e1": "保存"}, {"e1": "保存", "e5": "保存"})  # 还在原处的不动
    assert args == {"target": "e1"}


def test_typed_text_that_did_not_land_is_a_failure():
    driver = FakeDriver()
    driver.wrong = "别的字"
    r, driver, _, asked = agent_runner(_built(D("type", text="你好")), driver)
    r.start("试试")
    wait_end(r)
    assert any("失败" in x and "别的字" in x for x in asked[-1]["done"])


def test_find_is_not_recorded_and_tells_the_model():
    driver = FakeDriver()
    driver.note = "还有约 3 项没列出"
    r, driver, _, asked = agent_runner(_built(D("find", text="加")), driver)
    r.start("试试")
    wait_end(r)
    assert ("find", "加") in driver.calls
    assert any("找到 1 项" in x for x in asked[-1]["done"])
    assert asked[-1]["note"] == "还有约 3 项没列出"


def test_task_across_programs_is_done_but_not_saved_as_a_flow():
    """流程只记一个窗口：跨程序存下来，回放会点错地方。"""

    class TwoApps(FakeDriver):
        app = "计算器"

        def open(self, target):
            super().open(target)
            self.app = target

        def app_name(self):
            return self.app

    saved = []

    class Lib(FakeLibrary):
        def save_built(self, *a, **k):
            saved.append(a)
            return "x/flows/x.yaml"

    r, _, _, _ = agent_runner([
        D("create_flow", name="抄结果"), D("open", target="计算器"), D("click", target="e1"),
        D("open", target="文本编辑"), D("click", target="e2"), D("finish", result="好了")], TwoApps(), Lib())
    r.start("算完写下来")
    st = wait_end(r)
    assert st["status"] == "done" and st["note"] == "好了" and saved == []


def test_finish_with_nothing_operated_is_sent_back_once():
    """计算器开着上次的结果：什么都没按就拿它回答，换个算式就错了。"""
    r, _, _, asked = agent_runner(_built(D("finish", result="96"), D("finish", result="打开了")))
    r.start("试试")
    st = wait_end(r)
    assert any("还没有操作过" in x for x in asked[-1]["done"])
    assert st["status"] == "done" and st["note"] == "打开了"


def test_said_names_finds_the_users_full_name_for_a_program():
    assert said_names("扫雷", ["打开练习扫雷，点开所有没有雷的格子"]) == ["练习扫雷"]
    assert said_names("便签", ["打开练习便签，把单号写进去"]) == ["练习便签"]
    assert said_names("练习扫雷", ["打开练习扫雷"]) == []
    assert said_names("QQ", ["给张三发消息"]) == []


def test_open_retries_with_the_name_the_user_said():
    driver = FakeDriver()
    def open_(target):
        driver.calls.append(("open", target))
        if target != "练习扫雷":
            raise LiveError(f"这台电脑上没找到「{target}」这个程序")
    driver.open = open_
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="扫雷", inputs={}), D("finish", result="好")], driver)
    r.start("打开练习扫雷")
    wait_end(r)
    assert driver.calls[:2] == [("open", "扫雷"), ("open", "练习扫雷")]
    assert "打开 练习扫雷" in asked[-1]["done"]


def test_a_program_that_is_already_open_is_reported_as_it_is_not_as_missing():
    driver = FakeDriver()
    def open_(target):
        driver.calls.append(("open", target))
        raise LiveError(f"{target}已经开着了，可能是用户自己在用的，我不碰它")
    driver.open = open_
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="贪吃蛇", inputs={}), D("fail", reason="开着")], driver)
    r.start("跟我玩一下贪吃蛇")
    wait_end(r)
    assert driver.calls == [("open", "贪吃蛇")]
    assert any("贪吃蛇已经开着了" in x for x in asked[-1]["done"])


def test_a_real_time_game_is_handed_to_the_game_agent_and_its_scores_come_back(tmp_path, monkeypatch):
    fake = tmp_path / "fake_game.py"  # 假的游戏智能体：说两句话、报两局得分
    fake.write_text("import json, sys\n"
                    "print('保命中', flush=True)\n"
                    "for i, s in ((1, 7), (2, 12)):\n"
                    "    print('@cw ' + json.dumps({'round': i, 'score': s}), flush=True)\n"
                    "print('@cw ' + json.dumps({'end': {}}), flush=True)\n")
    monkeypatch.setattr(sys.modules[live_module.GameTools.__module__], "GAME_CMD", [str(fake)])
    driver = FakeDriver()
    driver.pid = lambda: 4242
    r, _, _, asked = agent_runner([D("create_flow", name="玩", app="贪吃蛇", inputs={}), D("play_game", rounds=2),
                                   D("finish", result="玩了两局")], driver)
    r._game = lambda: {"CW_GAME_DIR": str(tmp_path)}
    r.start("跟我玩一下贪吃蛇")
    wait_end(r)
    assert len(asked) == 3   # 玩的时候程序自己等，不问模型「要不要等」：打完才带着完成通知问下一步
    assert any(x.startswith("已在后台开始：任务 game1") for x in asked[-1]["done"])   # 后台任务：开了就返回
    assert any("game1" in x and "打完了" in x and "每局得分：7、12" in x for x in asked[-1]["notices"])   # 完成通知


def slow_game(tmp_path, monkeypatch, pause):
    fake = tmp_path / "slow_game.py"  # 假的游戏智能体：每局之间停一会儿，好在玩的时候插话 / 叫停
    fake.write_text("import json, sys, time\n"
                    f"for i, s in ((1, 7), (2, 12)):\n    time.sleep({pause})\n"
                    "    print('@cw ' + json.dumps({'round': i, 'score': s}), flush=True)\n")
    monkeypatch.setattr(sys.modules[live_module.GameTools.__module__], "GAME_CMD", [str(fake)])
    driver = FakeDriver()
    driver.pid = lambda: 4242
    return driver


def test_you_can_talk_while_the_game_plays_and_get_an_answer(tmp_path, monkeypatch):
    driver = slow_game(tmp_path, monkeypatch, 0.6)
    r, _, _, asked = agent_runner([D("create_flow", name="玩", app="贪吃蛇", inputs={}), D("play_game", rounds=2),
                                   D("wait_agent", reply="在玩贪吃蛇，第 1 局"), D("finish", result="玩完了")], driver)
    r._game = lambda: {"CW_GAME_DIR": str(tmp_path)}
    r.start("跟我玩一下贪吃蛇")
    end = time.time() + 3
    while len(asked) < 2 and time.time() < end:   # 开始玩了，程序在等
        time.sleep(0.01)
    r.say("现在玩什么？")
    end = time.time() + 5
    while r.state()["status"] == "running" and time.time() < end:
        time.sleep(0.01)
    heard = next(a for a in asked if a["new_words"])
    assert heard["new_words"] == ("现在玩什么？",) and heard["jobs"][0].startswith("game1：玩「")   # 玩着就听到了，还知道进度
    assert heard["screen"] == ()   # 游戏在跑：画面归它，模型不看画面上的字（窗口里的局数常是旧的）
    assert r.state()["talk"][0]["reply"] == "在玩贪吃蛇，第 1 局"
    assert r.state()["talk"][0]["settled"]   # 想完了才标：页面等这个，不靠「操作中」去猜
    assert any("每局得分：7、12" in x for a in asked for x in a["notices"])   # 照样玩完


def test_job_kill_stops_the_game(tmp_path, monkeypatch):
    driver = slow_game(tmp_path, monkeypatch, 30)
    r, _, _, asked = agent_runner([D("create_flow", name="玩", app="贪吃蛇", inputs={}), D("play_game"),
                                   D("job_kill", job="game1"), D("finish", result="停了")], driver)
    r._game = lambda: {"CW_GAME_DIR": str(tmp_path)}
    began = time.time()
    r.start("跟我玩一下贪吃蛇")
    end = time.time() + 3
    while len(asked) < 2 and time.time() < end:
        time.sleep(0.01)
    r.say("别玩了")   # 你说了话才问模型：它决定停
    wait_end(r)
    assert time.time() - began < 3
    assert "已停掉 game1（玩「测试程序」，共 3 局）" in asked[-1]["done"]
    assert any("game1" in x and "停掉了" in x for x in asked[-1]["notices"])


def test_play_game_says_plainly_when_it_cannot_hand_over():
    r, _, _, asked = agent_runner([D("create_flow", name="玩", app="贪吃蛇", inputs={}), D("play_game"),
                                   D("finish", result="好")])
    r.start("跟我玩一下贪吃蛇")
    wait_end(r)
    assert any(x.startswith("play_game 失败：这里还不能") for x in asked[-1]["done"])


def test_typed_stale_spots_the_old_content_after_a_change():
    steers = ["等一下，改成：今天下雨了"]
    one = {"tool": "type", "args": {"text": "{内容}"}}
    assert typed_stale(one, {"内容": "今天天气真好"}, "发一条：今天天气真好", steers) == "今天天气真好"
    assert typed_stale(one, {"内容": "今天下雨了"}, "发一条：今天天气真好", steers) == ""
    assert typed_stale({"tool": "type", "args": {"text": "{内容}", "inputs": {"内容": "今天下雨了"}}},
                       {"内容": "今天天气真好"}, "发一条：今天天气真好", steers) == ""
    assert typed_stale(one, {"内容": "今天天气真好"}, "发一条：今天天气真好", ["快点"]) == ""


def test_old_content_is_not_typed_after_the_user_changed_it():
    driver = FakeDriver(page=(("e1", "输入框："), ("e2", "发表")))
    old = D("steps", list=[{"tool": "click", "args": {"target": "e1"}}, {"tool": "type", "args": {"text": "今天天气真好"}},
                           {"tool": "click", "args": {"target": "e2"}}])
    new = D("steps", list=[{"tool": "type", "args": {"text": "今天下雨了"}}, {"tool": "click", "args": {"target": "e2"}}])
    r, _, _, _ = agent_runner([D("create_flow", name="x", app="朋友圈", inputs={}), old, new, D("finish", result="发了")],
                              driver)
    opened = driver.open
    driver.open = lambda target: (opened(target), r._inbox.put("等一下，改成：今天下雨了"))  # 打开以后用户插话
    r.start("发一条：今天天气真好")
    wait_end(r)
    typed = "".join(c[1] for c in driver.calls if c[0] == "type")
    assert typed == "今天下雨了" and driver.calls.count(("click", "e2")) == 1


def test_route_needs_exactly_one_me():
    driver = FakeDriver(page=(("e1", "第0行： 2 口 4"), ("e2", "第1行： 2 口 口")))
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="游戏", inputs={}),
                                   D("route", to="4", me="2"), D("finish", result="好")], driver)
    r.start("合出 64")
    wait_end(r)
    assert not [c for c in driver.calls if c[0] in ("tap", "key")]
    assert any("有 2 个" in x for x in asked[-1]["done"])


def test_a_batched_type_with_new_inputs_types_the_new_content():
    driver = FakeDriver(page=(("e1", "输入框："), ("e2", "发表")))
    batch = D("steps", list=[{"tool": "click", "args": {"target": "e1"}},
                             {"tool": "type", "args": {"text": "{内容}", "inputs": {"内容": "今天下雨了"}}},
                             {"tool": "click", "args": {"target": "e2"}}])
    r, _, _, _ = agent_runner([D("create_flow", name="x", app="朋友圈", inputs={"内容": "今天天气真好"}), batch,
                               D("finish", result="发了")], driver)
    r.start("发一条：今天天气真好")
    wait_end(r)
    assert "".join(c[1] for c in driver.calls if c[0] == "type") == "今天下雨了"


def test_many_single_presses_get_one_hint_but_still_run():
    driver = FakeDriver(page=(("e1", "面朝东：前方通路"),))
    plan = [D("create_flow", name="x", app="游戏", inputs={})] + [D("press_key", key="Up")] * 6 + [D("finish", result="好")]
    r, _, _, asked = agent_runner(plan, driver)
    r.start("走迷宫")
    wait_end(r)
    assert len([c for c in driver.calls if c[0] in ("key", "tap")]) == 6
    assert sum("一下一下做了好几次" in x for x in asked[-1]["done"]) == 1
    assert asked[-1]["thoughts"][-1] and len(asked[-1]["thoughts"]) <= 3


def test_walk_goes_on_without_asking_and_the_map_reaches_the_model():
    from test_walk import Maze

    maze = Maze()
    driver = FakeDriver()
    driver.elements = lambda: [(f"e{i}", t) for i, t in enumerate(maze.texts())]
    driver.press_key = lambda key: (driver.calls.append(("key", key)), maze.press(key))
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="迷宫", inputs={}), D("walk", key="Up"),
                                   D("walk", key="Up"), D("finish", result="好")], driver)
    r.start("走迷宫找钥匙")
    wait_end(r)
    first = next(x for x in asked[2]["done"] if x.startswith("walk"))
    assert "前进 2 下" in first and "右边通路" in first  # 一次走到岔路口
    assert "自己的地图" in asked[2]["note"] and "(2,0)" in asked[2]["note"]
    assert len(asked) == 4  # 一共只问了 4 次模型


def test_walk_turns_to_a_compass_direction_by_itself():
    from test_walk import Maze

    maze = Maze()
    driver = FakeDriver()
    driver.elements = lambda: [(f"e{i}", t) for i, t in enumerate(maze.texts())]
    driver.press_key = lambda key: (driver.calls.append(("key", key)), maze.press(key))
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="迷宫", inputs={}), D("walk", key="Up"),
                                   D("walk", dir="南"), D("walk", to="2,0"), D("finish", result="好")], driver)
    r.start("走迷宫找钥匙")
    wait_end(r)
    keys = [c[1] for c in driver.calls if c[0] == "key"]
    assert keys[:3] == ["Up", "Up", "Right"]  # 面朝东，往南 = 先右转
    said = [x for x in asked[-1]["done"] if x.startswith("walk")]
    assert "已经在" in said[-1] or "到了" in said[-1]


def test_a_run_of_only_arrow_keys_is_not_kept_as_a_flow():
    shot = np.zeros((2, 2, 3), np.uint8)
    assert just_moves([Recorded("按 Up", shot, key="up")] * 10)
    assert not just_moves([Recorded("按 Up", shot, key="up")] * 3)
    assert not just_moves([Recorded("按 Up", shot, key="up")] * 9 + [Recorded("按 Enter", shot, key="enter")])


def test_revisits_flag_a_position_seen_a_third_time_but_not_counters():
    from cyber_worker.flow.live import _Revisits
    r = _Revisits()
    a = ["已移动 1 次", "3行2列 6", "3行3列 空"]
    b = ["已移动 2 次", "3行2列 空", "3行3列 6"]
    assert r.after(a) == "" and r.after(b) == ""
    assert r.after(["已移动 3 次", *a[1:]]) == ""  # 第二次：还可能是正常的回头
    assert "出现过 2 次" in r.after(["已移动 5 次", *a[1:]])
    maze = ["面朝东。前方：通路  左边：墙  右边：墙"]  # 迷宫里一样的走廊到处都是：按位置分
    assert all(r.after(maze, ((x, 0), 1)) == "" for x in range(5))
    assert r.after([]) == ""


def test_retro_keeps_each_thought_next_to_what_happened():
    from cyber_worker.flow.live import Run, retro
    run = Run("r", "走迷宫")
    run.trace += ["往西走（撞墙）", "用户刚补充：别找栅栏了，直接去出口"]
    run.retro += [*run.trace[:1]]
    run.retro_at = 1
    run.retro.append("想：拉杆拉过了，回去看栅栏")
    run.trace.append("往东走")
    # 复盘：当时怎么想的夹在做了什么中间，纠正在说的那一步，最后一步的结果也在
    assert retro(run) == ["往西走（撞墙）", "想：拉杆拉过了，回去看栅栏", "用户刚补充：别找栅栏了，直接去出口", "往东走"]
    assert retro(Run("r", "x")) == []


def test_saying_done_while_the_screen_says_not_yet_is_sent_back():
    from cyber_worker.flow.live import left_on_screen
    hud = ["6×6 数独：每行、每列、每个宫里 1-6 各出现一次。还空着 10 格。先点一个空格"]
    assert left_on_screen("数独填完了，全部正确。", hud) == "还空着 10 格"
    assert left_on_screen("拼好了", ["剩余：3"]) == "剩余：3"
    assert left_on_screen("数独填完了", ["还空着 0 格"]) == ""  # 真做完了
    assert left_on_screen("占位", hud) == "还空着 10 格"  # 没说做完也是交差：核对一次
    assert left_on_screen("全部正确", ["第 3 关"]) == ""
    assert left_on_screen("我赢了", ["你赢了！一共出了 5 手", "右家还剩 5 张，左家还剩 7 张"]) == ""  # 剩的是对手的牌


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 才有虚拟屏")
def test_a_window_the_screenshot_tool_cannot_grab_is_cut_from_the_live_frames():

    import cv2

    from cyber_worker.flow.io.base import WindowGeometry
    from cyber_worker.flow.io.mac_live import MacVirtualDisplay, capture_on

    display = MacVirtualDisplay()
    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[100:200, 300:500] = 200
    display._frames = type("F", (), {"latest": cv2.imencode(".png", frame)[1].tobytes(), "at": 1e12})()
    display._id = 1
    import cyber_worker.flow.io.mac_live as ml
    real = ml.Quartz.CGDisplayBounds
    ml.Quartz.CGDisplayBounds = lambda _id: type("B", (), {"origin": type("O", (), {"x": 2000.0, "y": 0.0})(),
                                                           "size": type("S", (), {"width": 1920.0, "height": 1080.0})()})()
    try:
        def fails(_geo):  # 系统截屏截不到虚拟屏上的窗口：不该先去试它
            raise AssertionError("先用了系统截屏")
        img = capture_on(display, fails)(WindowGeometry(2300, 100, 200, 100, scale=1.0))
    finally:
        ml.Quartz.CGDisplayBounds = real
    assert img.shape[:2] == (100, 200) and int(img.min()) >= 190  # 裁到的正是那个窗口


def test_the_conversation_is_kept_until_the_program_restarts():
    r, _, _, asked = agent_runner([D("finish", result="你好呀"), D("finish", result="又见面了")])
    r.say("你好")
    wait_end(r)
    r.say("还记得我吗")
    wait_end(r)
    assert asked[-1]["history"] == (("你好", "你好呀"),)  # 刷新、换页都不忘：模型接得上话
    kept = r.transcript()
    assert [e["run"]["text"] for e in kept] == ["你好", "还记得我吗"]  # 页面照着重画的记录
    assert kept[1]["run"]["note"] == "又见面了" and kept[1]["run"]["status"] == "done"
    assert all(set(s) <= {"name", "think", "action", "hit", "failed"} for e in kept for s in e["run"]["steps"])


def test_questions_sent_while_it_is_still_thinking_are_answered_together_next():
    import threading as th
    gate = th.Event()
    answers = iter(["我会算数", "我叫小张"])
    asked = []

    def chat(text, history, persona):
        asked.append(text)
        if len(asked) == 1:
            gate.wait(2)  # 还在想第一句怎么回的时候，第二句到了
        return next(answers)

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=lambda *a, **k: D("finish", result="不该走到这里"), chat=chat)
    r.say("你会什么")
    time.sleep(0.05)
    assert r.say("你叫什么")[1] == "queued"  # 还不知道要动手：排队，不当插话
    assert r.say("你几岁")[1] == "queued"
    gate.set()
    end = time.time() + 3
    while (len(asked) < 2 or r.state()["status"] in ("running", "waiting")) and time.time() < end:
        time.sleep(0.01)
    assert asked == ["你会什么", "你叫什么\n你几岁"] and r.state()["status"] == "done"
    assert r.state()["prev"]["text"] == "你会什么" and r.state()["prev"]["status"] == "done"  # 页面靠它给上一句收尾


def test_words_sent_once_it_is_planning_work_are_an_interjection():
    """已经确定要干活（页面写着「规划中」）、还一步没做时插的话：交给它，不排队。"""
    import threading as th
    gate = th.Event()

    def plan(*a, **k):
        gate.wait(2)  # 还在规划第一步
        return D("finish", result="好")

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=plan)
    r.say("打开计算器")
    time.sleep(0.05)
    assert r.state()["task"] and not r.state()["steps"]
    assert r.say("顺便算一下 1+1")[1] is True
    assert r.state()["talk"][0]["you"] == "顺便算一下 1+1"
    gate.set()
    wait_end(r)


def test_small_talk_takes_the_short_road_and_work_does_not():
    from cyber_worker.flow.live import tasky
    asked = []
    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=lambda *a, **k: asked.append(a[0]) or D("finish", result="开好了"),
                   chat=lambda text, history, persona: "我是小张，有事你说。" if "谁" in text else None)
    r.say("你是谁")
    st = wait_end(r)
    assert st["note"] == "我是小张，有事你说。" and asked == [] and not st["task"]  # 闲聊：不走完整规划，也不算干活
    r.say("你今天怎么样")
    st = wait_end(r)
    assert st["note"] == "开好了" and asked == ["你今天怎么样"] and st["task"]  # 短路拿不准：回到完整规划，算干活
    assert not tasky("打开计算器算一下 1+1") and not tasky("西湖音乐喷泉晚上几点开始")  # 要不要动手由短路按意思判断
    assert tasky("下载 https://example.com/v/1") and tasky("分析一下 a.mp4")  # 链接、视频文件：格式上看得出


def test_reach_out_is_remembered_and_never_interrupts_work():
    """它主动开口：说了记进最近的对话（你接着回它听得懂）；手上有活时不开口。"""
    heard = []
    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=lambda *a, **k: D("finish", result="好"),
                   reach=lambda why, history, persona: heard.append((why, history)) or "早呀，今天忙不忙？",
                   chat=lambda text, history, persona: heard.append(("chat", history)) or "还行")
    assert r.reach("morning") == "早呀，今天忙不忙？"
    r.say("还行吧")
    wait_end(r)
    assert heard[-1] == ("chat", (("", "早呀，今天忙不忙？"),))
    assert [e["kind"] for e in r.transcript()] == ["reach", "run"]  # 聊天窗重画时它主动说的那句也在，按先后
    r._run.status = "running"
    assert r.reach("care") is None and len(heard) == 2
    assert LiveRunner(None).reach("morning") is None  # 没接模型：不说


def test_batch_goes_on_when_the_program_redraws_every_control():
    """扫雷、数独这类每点一下整盘重画、编号全换：按名字认得出就接着点，不用点一下问一次。"""
    driver = FakeDriver(page=(("e1", "1行1列未开"), ("e2", "1行2列未开"), ("e3", "1行3列未开")))
    clicked = []

    def click(ref):
        name = dict(driver.page)[ref]
        clicked.append(name)
        n = len(clicked) * 10  # 整盘重画：编号全是新的，点过的那格变成数字
        driver.page = [(f"e{n + i}", "已开" if t == name else t) for i, (_, t) in enumerate(driver.page)]

    driver.click = click
    batch = D("steps", list=[{"tool": "click", "args": {"target": r}} for r in ("e1", "e2", "e3")])
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="扫雷", inputs={}), batch, D("finish", result="好")], driver)
    r.start("点开")
    assert wait_end(r)["status"] == "done"
    assert clicked == ["1行1列未开", "1行2列未开", "1行3列未开"] and len(asked) == 3


def test_every_ask_is_timed_and_handed_over_when_the_task_ends():
    kept = []
    r, _, _, _ = agent_runner([D("create_flow", name="x", app="记事本", inputs={}), D("click", target="e1"),
                               D("finish", result="好")])
    r._record = kept.append
    r.start("写")
    wait_end(r)
    asks = kept[0]["asks"]
    assert kept[0]["status"] == "done" and [a["tool"] for a in asks] == ["create_flow", "click", "finish"]
    assert all({"at", "read", "think", "act"} <= set(a) for a in asks) and any("点击" in x for x in asks[1]["did"])


def test_read_all_stitches_screenshots_when_controls_have_no_text():
    """读不到控件上的字的程序：程序自己一屏屏滚着截图拼成长图，认一次字，中间不问模型。"""
    content = np.random.default_rng(3).integers(0, 255, (900, 100, 3), dtype=np.uint8)
    driver = FakeDriver(page=(("e1", ""),))
    top = {"y": 0}
    driver.capture = lambda: content[top["y"]:top["y"] + 300]
    driver.scroll = lambda direction, amount=5, ref=None: top.update(y=min(top["y"] + 200, 600))
    seen_heights = []

    def read(image):
        seen_heights.append(image.shape[0])
        return "张三：周六爬山\n李四：好的"

    r, _, _, asked = agent_runner([D("create_flow", name="x", app="聊天", inputs={}), D("read_all"), D("finish", result="好")],
                                  driver)
    r._read_text = read
    r.start("看看群里说了什么")
    assert wait_end(r)["status"] == "done"
    assert seen_heights == [900] and len(asked) == 3  # 整页拼成一张，只认一次、只问三次模型
    assert any("截长图读全部" in x and "到头了" in x for x in asked[-1]["done"])


def test_words_sent_while_it_thinks_answer_the_question_it_then_asks():
    """它还在想的时候你又说了一句，接着它问了个问题：排着队的那句就是回答，不让你对着问题等到超时。"""
    import threading as th
    gate = th.Event()
    asked = []

    def chat(text, history, persona):  # 闲聊短路想了一会儿，交回给完整的规划
        gate.wait(2)

    def plan(task, building, variables, done, *a, **k):
        asked.append(tuple(done))
        if len(asked) == 1:
            return D("ask_user", question="用哪个搜索引擎？")
        return D("finish", result="用谷歌搜了")

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=plan, chat=chat)
    r.say("帮我找个资料")
    time.sleep(0.05)
    assert r.say("谷歌")[1] == "queued"
    gate.set()
    st = wait_end(r)
    assert st["status"] == "done" and st["text"] == "帮我找个资料" and len(asked) == 2  # 同一件事里接着做，没有另开一句
    assert any("用户回答：谷歌" in x for x in asked[1]) and st["talk"][0]["answer"]


def test_a_variable_inside_a_web_address_is_filled_before_opening():
    r, driver, _, _ = agent_runner([D("create_flow", name="搜索", inputs={"搜索词": "长江多长"}),
                                    D("open", target="https://example.com/s?wd={搜索词}"), D("finish", result="好")])
    r.start("上网搜一下长江多长")
    wait_end(r)
    assert ("open", "https://example.com/s?wd=长江多长") in driver.calls


def test_a_long_task_goes_on_while_it_keeps_seeing_new_things():
    """步数上限只拦「在耗」的：一直有新东西（新的字）就接着做，不会走到 60 步被一刀切。"""
    driver = FakeDriver()
    driver.click = lambda ref: driver.page.append((f"n{len(driver.page)}", f"新内容{len(driver.page)}"))
    targets = ["e1", *[f"n{i}" for i in range(2, 76)]]  # 每次点刚出来的那个：不是原地重复
    answers = [D("create_flow", name="x", app="长任务", inputs={}), *[D("click", target=t) for t in targets],
               D("finish", result="做完了")]
    r, _, _, asked = agent_runner(answers, driver)
    r.start("做一件很长的事")
    assert wait_end(r)["status"] == "done" and len(asked) == 77


def test_reading_upwards_is_remembered_top_to_bottom_and_says_both_ends():
    from cyber_worker.flow.live import both_ends, keep_in_order

    viewed = {"最新的一条": None, "中间一条": None}
    keep_in_order(viewed, ["最早的一条", "中间一条", "最新的一条"])
    assert list(viewed) == ["最早的一条", "中间一条", "最新的一条"]
    assert "最上面是：「最早的一条" in both_ends(list(viewed)) and "最新的一条」" in both_ends(list(viewed))


def test_walk_on_a_whole_map_points_to_route():
    """整张地图都在画面上（没有「面朝东」这类字）：走路工具用不了，提示要指向寻路，不能让它自己数格子按方向键。"""
    driver = FakeDriver()
    rows = ["#####", "#我.G#", "#####"]
    driver.elements = lambda: [(f"e{i}", t) for i, t in enumerate(rows)]
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="迷宫", inputs={}), D("walk", dir="东"),
                                   D("finish", result="好")], driver)
    r.start("走到出口")
    wait_end(r)
    told = next(x for x in asked[2]["done"] if x.startswith("walk 失败"))
    assert "route" in told and "用 key、turn 走" not in told


def test_an_opened_program_sits_in_the_middle_of_the_live_screen():
    """程序窗口摆到虚拟屏正中；比屏幕大就在虚拟屏上缩到放得下（不在你的屏幕上改），不让缩就贴左上角。"""
    from cyber_worker.flow.live import EDGE, LiveError, place
    screen = (2000.0, 0.0, 1600.0, 1000.0)

    class Sized(FakeDriver):
        def __init__(self, w, h, known=True, resizable=True):
            super().__init__()
            self.size, self.known, self.resizable = (w, h), known, resizable

        def frame(self):
            return (10.0, 10.0, *self.size) if self.known else None

        def resize(self, w, h):
            if not self.resizable:
                raise LiveError("这个窗口不让改大小")
            return super().resize(w, h)

    small = Sized(400.0, 300.0)
    assert place(small, screen) == (2600.0, 350.0, 400.0, 300.0)
    assert small.moves == [(2600.0, 350.0)]  # 放得下：一步到正中
    big = Sized(1900.0, 1200.0)
    x, y, w, h = place(big, screen)
    assert (w, h) == (1600.0 - 2 * EDGE, 1000.0 - 2 * EDGE) and (x, y) == (2000.0 + EDGE, EDGE)
    assert big.moves[0] == (2000.0 + EDGE, EDGE)  # 先搬上虚拟屏，才改大小
    stuck = Sized(1900.0, 1200.0, resizable=False)
    assert place(stuck, screen)[:2] == (2000.0 + EDGE, EDGE)  # 不让缩：贴左上角，尽量多露出来
    unknown = Sized(400.0, 300.0, known=False)
    assert place(unknown, screen)[:2] == (2600.0, 350.0)  # 先读不到大小：搬上去量了再居中


def test_a_named_flow_runs_without_asking_the_model():
    """起始窗口的例子点名要跑的流程：先打开流程的起点（网址），在虚拟屏里回放，不问模型；流程自己的「结束」照实交回。"""
    class Named(FakeLibrary):
        def replay(self, flow_id, variables, io, gate):
            self.replayed = (flow_id, variables)
            return self.result

    lib = Named()
    lib.back = {"给本项目点个赞": ("github/flows/star.yaml", "https://github.com/x/y")}
    lib.result = ("ok", "已经赞过了")
    r, driver, _, asked = agent_runner([D("finish", result="不该问到我")], library=lib)
    r.say("打开 GitHub，给本项目点个赞", flow="给本项目点个赞")
    st = wait_end(r)
    assert st["status"] == "done" and st["note"] == "已经赞过了" and asked == []
    assert ("open", "https://github.com/x/y") in driver.calls and lib.replayed == ("github/flows/star.yaml", {})
    lib.result = ("ended", "要先登录 GitHub")
    r.say("打开 GitHub，给本项目点个赞", flow="给本项目点个赞")
    st = wait_end(r)
    assert st["status"] == "failed" and st["error"] == "要先登录 GitHub"
    assert lib.replays == [True, True]  # 流程自己判断该停：不算回放对不上，不会被停用


def test_a_clear_button_that_changes_nothing_does_not_stop_the_batch():
    """计算器已经是 0 再按「全部清除」：画面不变是本来就空，接着连点；别的按钮没变化照旧停下。"""
    class Still(FakeDriver):
        def click(self, ref):
            self.calls.append(("click", ref))  # 按了，画面不变

    driver = Still(page=(("e1", "全部清除"), ("e2", "1"), ("e3", "加")))
    r, _, _, asked = agent_runner([
        D("create_flow", name="x", app="计算器", inputs={}),
        D("steps", list=[{"tool": "click", "args": {"target": "e1"}}, {"tool": "click", "args": {"target": "e2"}},
                         {"tool": "click", "args": {"target": "e3"}}]),
        D("finish", result="好")], driver)
    r.start("清空再按 1")
    wait_end(r)
    clicks = [c for c in driver.calls if c[0] == "click"]
    assert clicks == [("click", "e1"), ("click", "e2")]  # 清除没变化不停；「1」没变化才停
    did = asked[-1]["done"]
    assert any("本来就是空的" in x for x in did) and any(x.endswith("（画面没有变化）") for x in did)


def test_each_step_in_a_batch_reports_what_newly_appeared():
    from cyber_worker.flow.live import new_texts
    before = {"e1": "全部清除", "e2": "显示：4+4"}
    after = {"e1": "全部清除", "e2": "8", "e3": "很长很长的一整段说明文字，超过了二十四个字所以不算结果的那种内容"}
    assert new_texts(before, after) == "（新出现：8）"
    assert new_texts(before, before) == ""


def test_the_virtual_display_and_its_programs_stay_for_the_next_task_when_kept():
    r, driver, display, asked = agent_runner([D("create_flow", name="算", inputs={}), D("open", target="计算器"),
                                              D("finish", result="好"), D("finish", result="好"),  # 建了流程没动手：会再问一次
                                              D("finish", result="还在"),
                                              D("open", target="计算器"), D("finish", result="开着")])
    r.keep_display = True
    r.start("打开计算器")
    first = wait_end(r)
    assert first["kept"] and not display.stopped and not driver.closed  # 虚拟显示器和程序都留着
    assert getattr(driver, "strays_dropped", 0) == 1  # 启动了却没接上窗口的程序：每件事完都关
    r.start("再看看计算器")
    second = wait_end(r)
    assert second["note"] == "还在" and second["kept"] and not second["live"]  # 没在屏上动手：直播窗不打开（不闪一下）
    assert any(a["screen"] for a in asked[3:])  # 接着用留着的程序：一上来就看得到画面
    second_worker = r._workers[r._focus]
    _until(lambda: second_worker.frame == b"jpeg")  # 留着的屏换了主人：画面送给新帮手，不是做完的那个
    r.start("打开计算器看看")
    third = wait_end(r)
    assert third["note"] == "开着" and third["live"]  # 真要在屏上动手了：直播窗才打开，用的是同一块
    r.release()
    assert display.stopped and driver.closed


def test_the_virtual_display_closes_after_the_task_when_not_kept():
    r, driver, display, _ = agent_runner([D("create_flow", name="算", inputs={}), D("open", target="计算器"),
                                          D("finish", result="好")])
    r.start("打开计算器")
    assert not wait_end(r)["kept"] and display.stopped and driver.closed


def test_words_that_go_on_with_the_last_task_skip_the_small_talk_road():
    from cyber_worker.flow.live import goes_on
    assert goes_on("再算21~50。", True) and goes_on("接着做", True) and goes_on("那换成 B 口", True)
    assert not goes_on("再算21~50。", False)  # 上一件只是聊天：照常走短路
    assert not goes_on("你叫什么", True)
    chatted = []
    r, _, _, _ = agent_runner([D("finish", result="算好了"), D("finish", result="又算好了")])
    r._chat = lambda text, history, persona: chatted.append(text) or ("心算的答案" if "再" in text else None)
    r.start("打开计算器算一下1+1")
    wait_end(r)
    r.start("再算21~50。")
    st = wait_end(r)
    assert st["result"] == "又算好了" and "再算21~50。" not in chatted  # 接着干活，不是心算一个答案


def test_job_progress_says_which_round_is_being_played():
    from cyber_worker.flow.live import Job, Step
    job = Job("game1", "玩「贪吃蛇」3 局", Step(name="玩", think=""))
    job.playing, job.step.facts = 1, {"score": "99"}
    assert "已打完 0 局，正在打第 1 局，这局现在 99 分" in job.progress()
    job.scores, job.step.moment = [120], "round"
    assert "正在打" not in job.progress()     # 这局打完了、下一局还没开


def test_each_worker_thread_sees_only_its_own_state():
    import threading

    from cyber_worker.flow.workers import Worker
    r = LiveRunner(None)
    a, b = Worker("w1"), Worker("w2")
    r._workers, r._focus = {"w1": a, "w2": b}, "w1"
    seen = {}

    def look(name):
        r._inbox.put(name)
        seen[name] = r._w.id
    t = threading.Thread(target=r._bound(b, look, "b"))
    t.start()
    t.join()
    look("api")   # 页面接口的线程：落在正看着的那个上
    assert seen == {"b": "w2", "api": "w1"}
    assert b.inbox.get_nowait() == "b" and a.inbox.get_nowait() == "api"


def test_a_new_task_gets_a_new_worker():
    driver = FakeDriver()
    r, _, _, _ = agent_runner([D("finish", result="好了"), D("finish", result="又好了")], driver)
    r.start("帮我打开计算器")
    wait_end(r)
    first = r._focus
    r.start("再打开一次")
    wait_end(r)
    assert r._focus != first and r._workers[first].run.status == "done"  # 做完的帮手留一会儿，页面拿到结果

    from cyber_worker.flow import live as live_mod
    live_mod.FINISHED_KEEP, keep = 0.0, live_mod.FINISHED_KEEP
    try:
        assert [w["id"] for w in r.state()["workers"]] == [r._focus]  # 过了就从帮手栏里去掉
    finally:
        live_mod.FINISHED_KEEP = keep


def _parallel_runner(route):
    """w1 一直在玩（卡在 gate 上、手上有后台任务），别的帮手照常做完。"""
    import threading

    from cyber_worker.engine.coordinator import Route
    gate = threading.Event()
    driver = FakeDriver()
    display = FakeDisplay()
    asked = {}

    def plan(task, building, variables, done, screen, operations=(), history=(), steers=(), persona="", note="",
             viewed=(), groups=None, fresh=frozenset(), thoughts=(), new_words=(), jobs=(), notices=(), goal="", parts=()):
        asked.setdefault(task, []).append({"done": done, "new_words": new_words})
        if task.startswith("一直玩"):
            gate.wait(3)
            return D("finish", result="玩完了")
        if "计算器" in task and len(asked[task]) == 1:
            return D("open", target="计算器")
        return D("finish", result=f"{task}：好了")

    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, driver), plan=plan, route=lambda w, roster, h: route(w, roster, Route),
                   icons={"desktop": "🖥️", "game": "🎮"})
    r._jobs_of = lambda w: ["game1"] if w.run.text.startswith("一直玩") else []
    return r, gate, asked


def _until(cond):
    end = time.time() + 3
    while time.time() < end:
        if cond():
            return
        time.sleep(0.005)
    raise AssertionError("等不到")


def test_a_new_errand_while_playing_gets_its_own_worker():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="查天气xx"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    _, kind = r.say("帮我查下明天的天气")
    assert kind == "dispatched"
    w2 = r._workers["w2"]
    _until(lambda: w2.run.status == "done")
    assert r._workers["w1"].run.status == "running"  # 玩的那个没被打断
    assert w2.short == "查天气x" and w2.icon == "🖥️"  # 简称最多 4 个字
    st = r.state()
    assert st["worker"] == "w1" and {w["id"] for w in st["workers"]} == {"w1", "w2"}  # 做完了：换回还在干的那个
    done_card = next(w for w in st["workers"] if w["id"] == "w2")
    assert done_card["run"]["note"] == "帮我查下明天的天气：好了"  # 页面从这里拿到它的结果
    gate.set()
    _until(lambda: r._workers["w1"].run.status == "done")


def test_words_about_the_game_go_to_the_game_worker_and_stop_stops_only_it():
    calls = []

    def route(words, roster, Route):
        calls.append([w["id"] for w in roster])
        return Route("stop", "w1") if "别玩" in words else Route("steer", "w1")
    r, gate, asked = _parallel_runner(route)
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    assert r.say("现在几分？")[1] is True
    assert r._workers["w1"].inbox.get_nowait() == "现在几分？"
    assert r.say("别玩了")[1] == "stopped"
    w1 = r._workers["w1"]
    assert not w1.cancel.is_set() and w1.stopping and not r._busy()   # 先把「好，这就停」说完再停；这时已经不接话
    _until(lambda: w1.cancel.is_set())
    gate.set()
    _until(lambda: w1.run.status == "stopped")
    assert calls == [["w1"], ["w1"]]


def test_two_workers_never_drive_the_same_program():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="算"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r._workers["w1"].programs.add("计算器")
    r.say("打开计算器算一下")
    _until(lambda: r._workers["w2"].run.status == "done")
    assert any("正在用" in x for x in asked["打开计算器算一下"][-1]["done"])
    gate.set()


def test_a_missing_or_confused_coordinator_steers_to_the_worker_in_front():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("steer", "w9"))  # 没有这个帮手
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    assert r.say("快点")[1] is True and r._workers["w1"].inbox.get_nowait() == "快点"
    gate.set()


def test_short_names_drop_polite_words():
    from cyber_worker.flow.workers import short_of
    assert short_of("帮我查下明天的天气") == "查下明天"
    assert short_of("贪吃蛇连续玩3局") == "贪吃蛇连"
    assert short_of("https://www.bilibili.com/video/BV1x/") == "链接"  # 只有链接：不叫「http」
    assert short_of("下载这个视频 https://example.com/v") == "下载这个"


def test_writing_a_long_story_about_a_programmer_is_not_a_task():
    from cyber_worker.flow.live import tasky
    assert not tasky("给我写一篇1500字的小故事，讲一只猫当程序员")   # 写作：先走闲聊短路
    assert not tasky("程序员是做什么的")
    assert tasky("把 https://example.com/a 的内容写成1500字的文章") is False  # 要长文：短路先看


def test_a_step_the_model_cant_decide_while_the_game_plays_just_keeps_waiting(tmp_path, monkeypatch):
    driver = slow_game(tmp_path, monkeypatch, 0.3)
    r, _, _, asked = agent_runner([D("create_flow", name="玩", app="贪吃蛇", inputs={}), D("play_game", rounds=2),
                                   D("finish", result="玩完了")], driver)
    r._game = lambda: {"CW_GAME_DIR": str(tmp_path)}
    plan, failed = r._plan, []

    def stuck_once(*a, **k):
        if k.get("jobs") and not failed:
            failed.append(1)
            raise LiveError("下一步该怎么做没想出来", "")
        return plan(*a, **k)
    r._plan = stuck_once
    r.start("跟我玩一下贪吃蛇")
    end = time.time() + 3
    while len(asked) < 2 and time.time() < end:
        time.sleep(0.01)
    r.say("玩到第几局了")   # 玩的时候插话才问模型：这一问没想出来
    wait_end(r)
    assert failed and r.state()["status"] == "done"   # 没想出来：接着等，游戏照样玩完
    assert any("每局得分：7、12" in x for a in asked for x in a["notices"])


def test_small_talk_while_workers_run_is_answered_without_a_worker():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("answer"))
    r._chat = lambda text, history, persona: "我叫小助手" if "叫" in text else None
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    assert r.say("你叫什么") == ("", "answered") and r.spoken == "我叫小助手"
    assert r._workers["w1"].inbox.empty() and len(r._workers) == 1  # 不打扰帮手，也不另派
    assert {k: v for k, v in r.transcript()[-1].items() if k != "at"} == {"kind": "chat", "you": "你叫什么", "text": "我叫小助手"}
    gate.set()


def test_unsure_words_get_a_question_back():
    q = "要另开一个帮手算，还是让玩游戏的顺便算？"
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("ask", text=q))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    assert r.say("算一下 88*77") == ("", "asked") and r.spoken == q
    assert r._history[-1] == ("算一下 88*77", q)  # 你回答时，总管看得到它刚问了什么
    gate.set()


def test_words_never_go_to_a_worker_that_is_stopping():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("steer", "w1"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r._workers["w1"].cancel.set()  # 点了停下，还没停完
    _, kind = r.say("贪吃蛇连续玩5局")
    assert kind is False and r._workers["w2"].run.text == "贪吃蛇连续玩5局"  # 开了新的，不塞给正在停的
    gate.set()


def test_a_worker_sent_while_another_works_never_takes_the_picture_by_itself():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="算"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r.say("打开计算器算一下")
    _until(lambda: r._workers["w2"].run.live)
    assert r._focus == "w1"  # 新帮手的屏开出来了也不换：用户点了才换
    assert r.focus("w2") and r._focus == "w2"
    gate.set()


def test_an_idle_program_left_by_another_worker_is_handed_over():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="算"))

    given = []

    class Old:
        def holds(self, t):
            return t == "计算器"

        def give_up(self, t):
            given.append(t)
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r._workers["w1"].driver = Old()  # 玩游戏的帮手那块屏上还开着计算器（上一件留下的），没在用
    r.say("打开计算器算一下")
    _until(lambda: r._workers["w2"].run.status == "done")
    assert given == ["计算器"]
    gate.set()


def test_the_transcript_follows_when_you_spoke_not_when_things_finished():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("answer"))
    r._chat = lambda text, history, persona: "我叫小助手" if "叫" in text else None
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r.say("你叫什么")
    assert [e["kind"] for e in r.transcript()] == ["active", "chat"]  # 还在玩的那件占着前面的位置
    gate.set()
    _until(lambda: r._workers["w1"].run.status == "done")
    _until(lambda: [e["kind"] for e in r.transcript()] == ["run", "chat"])  # 做完了也排在你后来那句前面


def test_a_workers_own_scene_sees_only_that_worker():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="查天气"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r.say("帮我查下明天的天气")
    w2 = r._workers["w2"]
    _until(lambda: w2.run.status == "done")
    mine = r.worker_state("w2")
    assert mine["worker"] == "w2" and mine["text"] == "帮我查下明天的天气" and mine["workers"] == []  # 不带帮手栏
    assert r.worker_state("w1")["text"] == "一直玩贪吃蛇" and r.state()["worker"] == "w1"   # 你看着的那个不受影响
    assert r.worker_state("w9") is None and r.worker_frame("w9") == (("w9", -1), None)
    w2.frame, w2.frame_version = b"jpg", 3
    assert r.worker_frame("w2") == (("w2", 3), b"jpg")
    gate.set()
    _until(lambda: r._workers["w1"].run.status == "done")


def test_replaying_a_flow_takes_over_a_program_left_open_by_another_worker():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="查字"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)

    class Left:  # 上一件事留下的屏：计算器还开着，没人在用
        def __init__(self):
            self.given = []

        def holds(self, target):
            return target == "计算器"

        def give_up(self, target):
            self.given.append(target)

    left = Left()
    r._kept = {"target": left}
    mine = object()
    r._claim("计算器", mine)
    assert left.given == ["计算器"]                       # 叫它放手，这边自己开（不再当成「你自己开着的」）
    gate.set()
    _until(lambda: r._workers["w1"].run.status == "done")


def test_a_finished_media_child_is_not_failed_by_macos_eperm(tmp_path, monkeypatch):
    """子进程报完结果正在退出时，对它的进程组发信号在 macOS 上会回 EPERM：结果照样交出去，不算失败。"""
    import signal

    from cyber_worker.flow import live as live_mod
    child = tmp_path / "child.py"
    child.write_text("import json, time\nprint('@cw ' + json.dumps({'done': {'ok': 1}}), flush=True)\ntime.sleep(0.5)\n")
    real = os.killpg

    def refuse(pid, sig):
        if sig == signal.SIGTERM:
            raise PermissionError(1, "Operation not permitted")
        return real(pid, sig)

    monkeypatch.setattr(os, "killpg", refuse)
    r = LiveRunner(None)
    job = live_mod.Job("video1", "分析视频", live_mod.Step("分析视频", ""))
    assert r._media_child(job, "video_brief", [str(child)], lambda done: f"做好了 {done['ok']}") == "做好了 1"


def test_a_pick_is_learned_only_when_the_task_ends():
    """选好的偏好先记着，事情做完才学（「记忆更新」跟在回答后面，不插在干活中间）。"""

    from cyber_worker.flow import live as live_mod
    learned = []
    r = LiveRunner(None)
    r.chose = lambda about, title, said: learned.append((about, title, said))
    run = live_mod.Run("r1", "https://www.example.com/video/abc")
    opts = [{"title": "视频分析", "detail": ""}, {"title": "打开网页看看", "detail": ""}]
    assert r._picked(run, "要哪种？", opts, "1", "只发来一个链接") == "1（选的是：视频分析）"
    assert learned == [] and run.choices[0]["picked"] == 0
    r._end(run, "done", note="分析好了")
    assert learned == [("只发来一个链接", "视频分析", "1")] and run.picks == []


def test_several_questions_answered_at_once_are_learned_one_by_one():
    """一次问几道题：交给模型的话写清每道题选了什么，每道题各记一份偏好；用不着的题不记。"""

    from cyber_worker.engine import choice
    from cyber_worker.flow import live as live_mod
    learned = []
    r = LiveRunner(None)
    r.chose = lambda about, title, said: learned.append((about, title))
    run = live_mod.Run("r1", "https://www.example.com/video/abc")
    qs = choice.clean_questions([
        {"header": "怎么处理", "question": "怎么处理？", "options": [{"title": "下载视频"}, {"title": "打开网页看看"}]},
        {"header": "下完以后", "question": "要分析吗？", "show_if": {"question": 1, "answer": "下载视频"},
         "options": [{"title": "只下载"}, {"title": "下载并分析"}]}])
    got = r._picked_many(run, "问你两件事", qs, "下载视频 · 只下载", "只发来链接")
    assert got == "怎么处理：下载视频；下完以后：只下载"
    r._picked_many(run, "问你两件事", qs, "打开网页看看", "只发来链接")
    r._end(run, "done", note="好了")
    assert learned == [("只发来链接，问「怎么处理」", "下载视频"), ("只发来链接，问「下完以后」", "只下载"),
                       ("只发来链接，问「怎么处理」", "打开网页看看")]


def test_a_background_media_job_keeps_no_recording():
    """接手留着的屏时已经开始录了：转成下载 / 视频分析这类后台任务，那段录像丢掉，之后也不再录。"""
    from types import SimpleNamespace

    from cyber_worker.flow.live import LiveRunner, Run

    class Capture:
        discarded = closed = False

        def discard(self):
            self.discarded = True

        def close(self, **kw):
            self.closed = True

    r = LiveRunner(None)
    run, cap = Run("r1", "https://example.com/v"), Capture()
    run.capture = cap
    r._media_job(run, SimpleNamespace(think="", args={}), "video_download", "下载视频", "v",
                 ["-c", "pass"], lambda done: "", "")
    assert cap.discarded and cap.closed and run.capture is None
    r._record_task(run, object())
    assert run.capture is None
    r._stop_jobs()


def test_a_link_downloaded_before_is_not_downloaded_again(tmp_path):
    import json as _json
    from types import SimpleNamespace

    from cyber_worker.flow.live import LiveRunner, Run

    url = "https://www.bilibili.com/video/BV1x/?vd_source=1"
    (tmp_path / "周末徒步").mkdir()
    (tmp_path / "周末徒步" / "周末徒步.mp4").write_bytes(b"x" * 2048)
    (tmp_path / "周末徒步" / "info.json").write_text(_json.dumps({"url": url, "seconds": 75, "height": 1080}), encoding="utf-8")
    r = LiveRunner(None)
    r.video_dir = tmp_path
    got = r._start_fetch(Run("r1", url), SimpleNamespace(think="", args={"url": "https://bilibili.com/video/BV1x"}))
    assert got.startswith("这个链接之前下过了") and "周末徒步.mp4" in got and "1080p" in got and not r._running_jobs()


def test_a_background_media_step_shows_as_running_before_the_first_progress_number():
    """后台任务一开始就转圈（不先画成打勾的一步再变圆环）；有百分比之前小字写它在做什么。"""
    from types import SimpleNamespace

    from cyber_worker.flow.live import LiveRunner, Run

    r = LiveRunner(None)
    run = Run("r1", "https://example.com/v")
    child = ("import time; print('@cw {\"step\": \"正在找视频\"}', flush=True); time.sleep(0.3);"
             "print('@cw {\"progress\": {\"got\": 1048576, \"total\": 4194304, \"eta\": 3}}', flush=True);"
             "print('@cw {\"step\": \"下载视频 25%\"}', flush=True); time.sleep(5)")
    r._media_job(run, SimpleNamespace(think="", args={}), "video_download", "下载视频", "v", ["-c", child],
                 lambda done: "", "")
    step = run.steps[-1]
    assert step.progress["pct"] is None  # 刚开始：已经算在跑
    _until(lambda: step.progress.get("text") == "正在找视频")
    _until(lambda: step.progress.get("pct") == 25)
    time.sleep(0.1)
    assert step.progress["pct"] == 25 and "MB" in step.progress["text"]  # 有了真进度，步骤文字不再盖掉它
    r._stop_jobs()


def test_app_do_changes_the_app_and_leaves_a_card_that_can_be_undone():
    r, _, _, asked = agent_runner([
        D("app_query", what="persona"),
        D("app_do", action="persona.stat", args={"field": "temper", "delta": -4}),
        D("app_do", action="persona.stat", args={"field": "talk", "value": 99}),
        D("app_do", action="nope.nope"),
        D("finish", result="好了")])

    class Reg:
        def __init__(self):
            self.value = {"temper": 9, "talk": 5}

        def query(self, what):
            return f"脾气 {self.value['temper']}"

        def run(self, name, args, said=""):
            if name != "persona.stat":
                raise ValueError(f"没有「{name}」这一项")
            key = args["field"]
            old = self.value[key]
            self.value[key] = max(1, min(10, args.get("value") or old + args["delta"]))
            return {"say": f"{key} {old} → {self.value[key]}",
                    "card": {"kind": "settings", "id": f"c{len(asked)}", "rows": [{"label": key}], "undo": True}}

        def merge(self, first, then):
            self.merged = (first, then)
    r.actions = Reg()
    r.start("你说话太冲了，换个温和点的语气")
    wait_end(r)
    done = asked[-1]["done"]
    assert done[0] == "查 persona：\n脾气 9"
    assert done[1] == "改了：temper 9 → 5" and done[2] == "改了：talk 5 → 10"
    assert done[3].startswith("app_do 失败：没有「nope.nope」")
    cards = r.state()["cards"]
    assert [c["kind"] for c in cards] == ["settings"]             # 一次回答里改的几项并进一张卡片
    assert [x["label"] for x in cards[0]["rows"]] == ["temper", "talk"]
    r.mark_card(cards[0]["id"], undone=True)
    assert r.state()["cards"][0]["undone"] is True
    assert not r.state().get("live")          # 改设置不用开虚拟屏


def _video_runner(route=None):
    """视频的活一件一件卡在各自的 gate 上，放行了才做完；记下按什么顺序开始做的。"""
    import threading

    gates, began = {}, []
    display = FakeDisplay()

    def plan(task, building, variables, done, *a, **k):
        if not done:
            began.append(task)
        gates.setdefault(task, threading.Event()).wait(3)
        return D("finish", result=f"{task}：好了")

    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=plan,
                   route=route or _video_route, icons={"desktop": "🖥️", "video": "🎬"})
    return r, gates, began


def _video_route(words, roster, history):
    """带话的视频活由总管看意图（这里总说是另一个视频的活）；只发链接的不该问它。"""
    from cyber_worker.engine.coordinator import Route
    assert not words.startswith("http"), "只发链接的视频活不该交给总管"
    return Route("dispatch", kind="video", short="视频")


def _release(gates, task):
    import threading
    gates.setdefault(task, threading.Event()).set()


def test_video_jobs_wait_in_line_and_run_one_after_another():
    r, gates, began = _video_runner()
    first, second = "下载这个视频 https://example.com/a", "分析一下 https://example.com/b"
    r.say(first)
    _until(lambda: began == [first])
    assert r.say(second) == ("", "queued") and r.queued_as == second and r.queued_place == 2
    assert r.say("下下来 https://example.com/c")[1] == "queued" and r.queued_place == 3
    assert r.busy()
    _release(gates, first)
    _until(lambda: began == [first, second])                     # 做完一个才开始下一个
    assert [w.kind for w in r._busy()] == ["video"]
    _release(gates, second)
    _until(lambda: len(began) == 3)
    _release(gates, began[2])
    _until(lambda: not r.busy())


def test_a_bare_link_while_busy_just_waits_in_line():
    r, gates, began = _video_runner()
    first = "下载这个视频 https://example.com/a"
    r.say(first)
    _until(lambda: began == [first])
    assert r.say("https://example.com/b")[1] == "queued" and r.queued_as == "https://example.com/b"
    _release(gates, first)
    _until(lambda: began == [first, "https://example.com/b"])  # 轮到它时由模型定怎么做
    _release(gates, began[1])
    _until(lambda: not r.busy())


def test_stopping_everything_drops_the_video_line():
    r, gates, began = _video_runner()
    first = "下载这个视频 https://example.com/a"
    r.say(first)
    _until(lambda: began == [first])
    r.say("下载 https://example.com/b")
    r.cancel()
    _release(gates, first)
    _until(lambda: not r.busy())
    assert began == [first]


def test_show_cards_carry_the_chosen_view_with_the_shots_pictures(tmp_path):
    from cyber_worker.flow.live import Run
    folder = tmp_path / "徒步记录"
    (folder / "shots").mkdir(parents=True)
    shots = []
    for n in range(1, 6):
        (folder / "shots" / f"shot{n:02d}.jpg").write_bytes(b"jpg")
        shots.append({"index": n, "start": n * 10.0, "end": n * 10.0 + 9, "image": str(folder / "shots" / f"shot{n:02d}.jpg")})
    (folder / "brief.json").write_text(json.dumps({"video": str(folder / "徒步记录.mp4"), "seconds": 60, "shots": shots}),
                                       encoding="utf-8")
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), FakeLibrary(), sleep=lambda s: None)
    r.video_dir = tmp_path
    run = Run("r1", "都找出来")
    run.auto_show = {"kind": "show", "view": "grid"}
    said = r._show_card(run, {"kind": "grid", "groups": [{"title": "0:10–0:30", "shots": [1, 2, 99]}]})
    card = run.cards[-1]
    assert "已经给用户看了" in said and run.auto_show is None                       # 模型自己给了：不再自动补
    assert card["view"] == "grid" and [h["n"] for h in card["groups"][0]["items"]] == [1, 2]   # 不存在的镜头号不画
    assert card["groups"][0]["items"][0]["image"] == "徒步记录/shots/shot01.jpg"
    r._show_card(run, {"kind": "table", "columns": ["时间", "在做什么"], "cells": [["0:10", "上山"]]})
    assert run.cards[-1]["cells"] == [["0:10", "上山"]]
    assert "失败" in r._show_card(run, {"kind": "image", "shots": [42]})
    r._show_card(run, {"kind": "list", "title": "所有视频", "rows": [{"text": "徒步记录", "small": "爬山"}]})
    assert "title" not in run.cards[-1] and run.cards[-1]["rows"][0]["text"] == "徒步记录"   # 纯文字列表不挂某个视频的名字
    (folder / "徒步记录.mp4").write_bytes(b"mp4")
    (folder / "info.json").write_text("{}", encoding="utf-8")
    rows = [{"text": "徒步记录", "video": "徒步记录"}, {"text": "没这个", "video": "海边"}]
    r._show_card(run, {"kind": "list", "title": "所有视频", "rows": rows})
    rows = run.cards[-1]["rows"]
    assert rows[0]["cover"] == "徒步记录/徒步记录.mp4" and "cover" not in rows[1]   # 每行带上那个视频的封面
    (folder / "summary.json").write_text(json.dumps({"overall": "爬到山顶看日出。下山吃饭。"}), encoding="utf-8")
    r._show_card(run, {"kind": "list", "title": "下载的视频", "videos": ["all"]})   # 名字、简介程序填；没要封面就不带
    want = {"time": "", "text": "徒步记录", "small": "爬到山顶看日出。"}
    assert run.cards[-1]["rows"] == [want]
    r._show_card(run, {"kind": "list", "videos": ["徒步"], "covers": True})
    assert run.cards[-1]["heading"] == "下载的视频 · 1 个"   # 没起标题也有个头
    assert "layout" not in run.cards[-1]                         # 没说样子：页面按条数定
    r._show_card(run, {"kind": "list", "videos": ["all"], "covers": True, "layout": "rows"})
    assert run.cards[-1]["layout"] == "rows"                     # 模型挑的排法照着画
    assert run.cards[-1]["rows"] == [want | {"cover": "徒步记录/徒步记录.mp4"}]
    assert "失败" in r._show_card(run, {"kind": "list", "videos": ["海边"]})
    (folder / "info.json").write_text(json.dumps({"seconds": 75}), encoding="utf-8")
    r._show_card(run, {"kind": "list", "videos": ["all"], "fields": ["name", "length"]})
    assert run.cards[-1]["rows"] == [{"time": "", "text": "徒步记录", "small": "", "length": "1:15"}]   # 只要名字和时长
    r._show_card(run, {"kind": "list", "videos": ["last"], "covers": True})
    assert [x["cover"] for x in run.cards[-1]["rows"]] == ["徒步记录/徒步记录.mp4"]   # 刚才那张上的那几个
    from cyber_worker.flow.live import shown_cards
    assert "列表「所有视频」，带图，2 项：徒步记录、没这个" in shown_cards(run.cards)   # 记进对话历史，接着问才知道是哪张


def test_show_puts_shots_of_several_videos_in_one_card_with_an_empty_slot(tmp_path):
    from cyber_worker.flow.live import Run
    for name in ("第1集", "第2集"):
        folder = tmp_path / name
        (folder / "shots").mkdir(parents=True)
        (folder / "shots" / "shot01.jpg").write_bytes(b"jpg")
        shots = [{"index": 1, "start": 3.0, "end": 9.0, "image": str(folder / "shots" / "shot01.jpg")}]
        (folder / "brief.json").write_text(json.dumps({"video": str(folder / f"{name}.mp4"), "seconds": 60, "shots": shots}),
                                           encoding="utf-8")
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), FakeLibrary(), sleep=lambda s: None)
    r.video_dir = tmp_path
    run = Run("r1", "几集放一起")
    groups = [{"title": "第1集", "video": "第1集", "shots": [1]}, {"title": "第3集", "shots": []},
              {"title": "第2集", "video": "第2集", "shots": [1]}]
    assert "已经给用户看了" in r._show_card(run, {"kind": "grid", "groups": groups})
    card = run.cards[-1]
    assert [g["title"] for g in card["groups"]] == ["第1集", "第3集", "第2集"]
    assert card["groups"][1]["items"] == []                                     # 没有的那段留着，页面放空图
    assert [g["items"][0]["image"] for g in (card["groups"][0], card["groups"][2])] == ["第1集/shots/shot01.jpg",
                                                                                        "第2集/shots/shot01.jpg"]
    assert [x["title"] for x in card["sets"]] == ["第1集", "第2集"] and card["groups"][2]["items"][0]["set"] == 1
    assert "第9集" in r._show_card(run, {"kind": "grid", "groups": [{"video": "第9集", "shots": [1]}]})   # 对不上的视频说出来
    r._show_card(run, {"kind": "list", "rows": [{"shot": 1, "video": "第1集", "title": "第1集"}, {"title": "第3集"}]})
    assert "image" in run.cards[-1]["rows"][0] and "image" not in run.cards[-1]["rows"][1] and "sets" not in run.cards[-1]


def test_full_search_results_are_saved_and_read_back_after_a_restart(tmp_path):
    from cyber_worker.engine.video_find import Hit
    from cyber_worker.flow.live import LiveRunner
    brief = {"shots": [{"index": 1, "image": str(tmp_path / "shots/shot01.jpg")}, {"index": 2, "image": "b.jpg"},
                       {"index": 1, "repeat": True}]}
    first = LiveRunner(None)
    found = first._found_in(tmp_path, brief)
    found["green hair"] = [Hit(2, 5.0, 8.0, "走过来", "你好", "b.jpg", 0.9)]
    first._keep_found(tmp_path, found)
    again = LiveRunner(None)._found_in(tmp_path, brief)  # 重启后：从视频文件夹读回来，图片按镜头号补上
    assert again == {"green hair": [Hit(2, 5.0, 8.0, "走过来", "你好", "b.jpg", 0.9)]}
    brief["shots"] = [{"index": 1, "image": "a.jpg"}]  # 重新分析过、镜头对不上：不用旧结果
    assert LiveRunner(None)._found_in(tmp_path, brief) == {}


def test_show_with_an_answer_ends_the_task_without_another_ask(tmp_path):
    folder = tmp_path / "徒步记录"
    (folder / "shots").mkdir(parents=True)
    (folder / "shots" / "shot01.jpg").write_bytes(b"jpg")
    shots = [{"index": 1, "start": 10.0, "end": 19.0, "image": str(folder / "shots" / "shot01.jpg")}]
    (folder / "brief.json").write_text(json.dumps({"video": str(folder / "徒步记录.mp4"), "seconds": 60, "shots": shots}),
                                       encoding="utf-8")
    r, _, _, asked = agent_runner([D("show", kind="image", shots=[1], answer="他第一次出现时在山脚下"),
                                   D("finish", result="不该再问到这一步")])
    r.video_dir = tmp_path
    r.start("看一下他第一次出现的镜头")
    wait_end(r)
    assert len(asked) == 1 and "他第一次出现时在山脚下" in r.state()["note"]
    assert r.state()["cards"][-1]["view"] == "image"


def test_an_old_analysis_without_a_summary_only_gets_the_summary_written(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.flow.live import Run
    from cyber_worker.flow.media import library
    folder = tmp_path / "徒步记录"
    (folder / "shots").mkdir(parents=True)
    video = folder / "徒步记录.mp4"
    video.write_bytes(b"mp4")
    shots = [{"index": 1, "start": 0.0, "end": 9.0, "image": str(folder / "shots" / "shot01.jpg"), "said": "出发了"}]
    library.save_json(folder, library.BRIEF, {"video": str(video), "seconds": 9, "shots": shots, "grids": [], "speech": True})
    r = LiveRunner(None)
    r.video_dir = tmp_path
    asked = []
    r.summarize = lambda stem, rows, seconds: asked.append(stem) or {"overall": "早上出发去爬山", "parts": []}
    run = Run("r1", "徒步记录讲了啥")
    said = r._start_video(run, SimpleNamespace(think="", args={"path": str(video)}))
    assert asked == ["徒步记录"] and "早上出发去爬山" in said and not r._running_jobs()  # 没开后台分析，直接写总结
    assert library.load_json(folder, library.SUMMARY)["overall"] == "早上出发去爬山"
    assert r._brief_without_summary(folder, video) is None  # 有总结了：下次要分析就是真的重新分析


def test_a_question_without_a_video_name_means_the_video_we_were_just_on(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.flow.live import Run
    from cyber_worker.flow.media import library
    talk, newest = tmp_path / "土豆姐的演讲", tmp_path / "海边日落"
    for i, folder in enumerate((talk, newest)):
        folder.mkdir()
        library.save_json(folder, library.BRIEF, {"video": str(folder / "v.mp4"), "seconds": 9,
                                                  "shots": [{"index": 1, "start": 0.0, "end": 9.0, "image": ""}]})
        os.utime(folder / library.BRIEF, (1000 + i, 1000 + i))
    r = LiveRunner(None)
    r.video_dir = tmp_path
    assert r._brief_folder("") == newest  # 对话里还没聊过视频：最近分析的那个
    r.find_moment = lambda *a, **k: SimpleNamespace(hits=[], total=0, answer="", notes=[], spans=lambda: [])
    r._start_find(Run("r1", "她讲了几次 Grok"), SimpleNamespace(think="", args={"video": "土豆姐", "what": "Grok"}))
    r._stop_jobs()
    assert r._brief_folder("") == talk    # 刚在这个视频里找过：下一句没说哪个，就是它


def test_web_lookup_runs_in_the_background_and_hands_back_data():
    from cyber_worker.engine.ports.web import SearchResult, WebPage, WebUnavailable
    from cyber_worker.flow.live import Run

    class Web:
        def search(self, query, count=8, allowed=(), blocked=()):
            return [SearchResult("Lauren Tan: Bio", "https://ai.engineer/speakers/lauren-tan", "known as poteto")]

        def fetch(self, url, max_chars=6000):
            if "blocked" in url:
                raise WebUnavailable("这个网站要先过人机验证，读不了，换一个来源")
            return WebPage(url, "Lauren Tan: Bio", "Lauren Tan, known as poteto, ...")

    r = LiveRunner(None)
    run = Run("r1", "土豆姐为什么叫土豆姐")
    assert "这里还不能上网查" in r._web_tool(run, "web_search", {"query": "土豆姐"}, "")  # 没接上：照实说
    r.web = Web()
    said = r._web_tool(run, "web_search", {"query": "土豆姐 Lauren Tan"}, "上网查一下")
    assert said.startswith("搜索「土豆姐 Lauren Tan」") and "poteto" in said and "读到的内容" in said  # 包成资料
    page = r._web_tool(run, "web_fetch", {"url": "https://ai.engineer/speakers/lauren-tan"}, "")
    assert page.startswith("看网页 https://ai.engineer") and "poteto" in page
    assert "人机验证" in r._web_tool(run, "web_fetch", {"url": "https://blocked.example.com"}, "")
    assert [s.name for s in run.steps] == ["搜索：土豆姐", "搜索：土豆姐 Lauren Tan", "看网页：Lauren Tan: Bio",
                                           "看网页：blocked.example.com"]


def test_several_phrasings_are_searched_together_and_a_long_page_comes_back_as_relevant_parts():
    from cyber_worker.engine.ports.web import SearchResult, WebPage
    from cyber_worker.flow.live import Run

    class Web:
        def search(self, q, count=8, allowed=(), blocked=()):
            return [SearchResult(f"{q} 结果", f"https://ex.com/{len(q)}", ""), SearchResult("共同", "https://both.com", "")]

        def fetch(self, url, max_chars=6000):
            body = "\n".join(["菜单 首页 关于"] * 400 + ["香山公园冬季 6:30 开园，17:00 停止入园。"] + ["页脚 版权"] * 400)
            return WebPage(url, "香山", body[:max_chars])

    r = LiveRunner(None)
    r.web = Web()
    run = Run("r1", "香山几点开门")
    said = r._web_tool(run, "web_search", {"query": "香山 开放时间", "queries": ["香山 开放时间", "Xiangshan park hours"]}, "")
    assert said.startswith("搜索「香山 开放时间」「Xiangshan park hours」") and said.index("both.com") < said.index("ex.com")
    assert run.steps[-1].name == "搜索：香山 开放时间 / Xiangshan park hours"
    page = r._web_tool(run, "web_fetch", {"url": "https://both.com", "focus": "冬季开园时间"}, "")
    assert "和「冬季开园时间」相关的" in page and "6:30 开园" in page and page.count("菜单") < 50
    assert "菜单" in run.sources.get(1).text  # 核对出处用的是全文（both.com 搜索时编的是 1 号）


def test_web_list_follows_next_pages_and_hands_back_the_main_group():
    from cyber_worker.engine.ports.web import ListItem, WebList, WebUnavailable
    from cyber_worker.flow.live import Run

    def page(n):
        items = tuple(ListItem(f"https://ex.com/v/{n}{i}?spm_id_from=x", f"视频{n}{i}", f"视频{n}{i} 3 天前") for i in range(3))
        menu = tuple(ListItem(f"https://ex.com/cat/{c}", c, c) for c in ("新番", "高清", "华语"))
        return WebList(f"https://ex.com/page/{n}", "分类", (items, menu), next=f"https://ex.com/page/{n + 1}", page=n, last=313)

    class Web:
        def list_page(self, url):
            n = int(url.rsplit("/", 1)[1])
            if n == 3:
                raise WebUnavailable("这个网站要先过人机验证，抓不了")
            return page(n)

    r = LiveRunner(None)
    run = Run("r1", "抓一下")
    r.web = Web()
    said = r._web_tool(run, "web_list", {"url": "https://ex.com/page/1", "pages": 5}, "")
    assert said.startswith("抓列表 https://ex.com/page/1「分类」第 1–2 页，一共 313 页")
    assert "第 1 组（6 条" in said and "视频21 — https://ex.com/v/21" in said and "spm_id_from" not in said  # 两页接着收
    assert "第 2 组（3 条" in said and "翻到第 3 页时停了：这个网站要先过人机验证" in said
    assert run.steps[-1].name == "抓列表：分类" and run.steps[-1].progress is None
    one = r._web_tool(run, "web_list", {"url": "https://ex.com/page/1"}, "")
    assert "下一页：https://ex.com/page/2" in one and "ask_user" in one


def test_show_lists_a_fetched_list_with_names_and_links_filled_by_the_program():
    from cyber_worker.engine.ports.web import ListItem, WebList
    from cyber_worker.flow.live import Run

    class Web:
        def list_page(self, url):
            items = tuple(ListItem(f"https://ex.com/v/{i}?spm_id_from=x", f"视频{i}", "") for i in range(1, 6))
            return WebList(url, "分类", (items,), page=1)

    r = LiveRunner(None)
    r.web = Web()
    run = Run("r1", "列出来")
    said = r._web_tool(run, "web_list", {"url": "https://ex.com/cat"}, "")
    assert "links 写 last" in said
    r._show_card(run, {"kind": "list", "links": "last"})
    card = run.cards[-1]
    assert card["heading"] == "分类 · 5 条"
    assert card["rows"][0]["title"] == "视频1" and card["rows"][0]["url"] == "https://ex.com/v/1"  # 去掉统计参数
    r._show_card(run, {"kind": "list", "links": "1", "items": [2, 4], "layout": "table"})
    assert [x["title"] for x in run.cards[-1]["rows"]] == ["视频2", "视频4"]
    assert "失败" in r._show_card(run, {"kind": "list", "links": "9"})
    r._show_card(run, {"kind": "list", "rows": [{"title": "a", "url": "javascript:alert(1)"}, {"title": "b", "url": "https://b.com"}]})
    assert "url" not in run.cards[-1]["rows"][0] and run.cards[-1]["rows"][1]["url"] == "https://b.com"  # 只认网址


def test_cards_shown_and_lists_are_on_hand_for_both_chat_and_work():
    from cyber_worker.flow.live import card_line

    assert card_line({"kind": "show", "heading": "分类 · 2 条", "rows": [{"title": "甲片"}, {"title": "乙片"}]}) \
        == "- 卡片「分类 · 2 条」：1. 甲片；2. 乙片"
    assert card_line({"kind": "nothing"}) == ""
    r = LiveRunner(None)
    r._keep({"kind": "run", "run": {"cards": [{"kind": "show", "heading": "清单", "rows": [{"title": "甲片"}]}]}})
    r._remember_list("分类", "https://ex.com/c", [type("I", (), {"title": "甲片", "url": "https://ex.com/1"})()])
    hand = r.on_hand(links=False)
    assert "  1. 甲片" in hand and not any("https://ex.com/1" in x for x in hand)  # 聊天只要名称
    assert "- 卡片「清单」：1. 甲片" in hand
    assert any("https://ex.com/1" in x for x in r.on_hand())


def test_sizes_switch_to_gb_only_from_one_gb():
    from cyber_worker.flow.live import job_progress
    from cyber_worker.flow.media.library import size_text

    assert (size_text(900 << 20), size_text(1584 << 20), size_text(300 << 10)) == ("900 MB", "1.5 GB", "300 KB")
    assert job_progress({"got": 123 << 20, "total": 1786 << 20})["text"] == "123 MB / 1.7 GB"  # 每个数各自换单位


def test_answers_after_a_card_drop_where_the_card_is():
    from cyber_worker.flow.live import drop_pointers
    assert drop_pointers("分类第一页共 36 条，列在上面了，点标题就能打开。一共 313 页。") == "分类第一页共 36 条，一共 313 页。"
    assert drop_pointers("HN 最新页 30 条帖子，列在上面了，点标题就能打开。") == "HN 最新页 30 条帖子。"
    assert drop_pointers("分析好了，731 个分镜。\n\n开头是采访。") == "分析好了，731 个分镜。\n\n开头是采访。"
    assert drop_pointers("都在下面 👇") == "都在下面 👇"  # 删完什么都不剩：原样


def test_a_resent_address_is_fetched_again_before_showing_its_old_list():
    from cyber_worker.engine import planner
    from cyber_worker.engine.planner import Rejected, Situation
    lists = ("清单 1「分类」（https://ex.com/cat，36 条，20:42 抓的）：", "  1. 甲片 — https://ex.com/1")
    show = {"think": "列出来", "tool": "show", "args": {"kind": "list", "links": "last"}}
    again = Situation(task="把这个分类列出来 https://ex.com/cat", lists=lists)
    with pytest.raises(Rejected, match="重新抓"):
        planner.check(show, again)
    planner.check(show, Situation(task="下第 1 个", lists=lists))  # 接着刚才清单的追问：直接用
    done = Situation(task="把这个分类列出来 https://ex.com/cat", lists=lists, done=(f"{planner.LISTED}https://ex.com/cat ……",))
    planner.check(show, done)  # 这次已经重新抓过


def test_an_answer_pointing_below_at_nothing_is_sent_back():
    from cyber_worker.flow.live import gives_nothing

    assert gives_nothing("第 1 页 36 条视频列表抓好了，标题和链接都在下面 👇")
    assert gives_nothing("就在刚才那条消息里，往上翻就能看到。")
    assert not gives_nothing("如下：\n1. 视频1 — https://ex.com/1\n2. 视频2 — https://ex.com/2")
    assert not gives_nothing("第 1 页一共 36 条，一共 313 页。")


def test_many_pages_crawl_in_the_background_into_a_table_and_the_list_is_kept(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from cyber_worker.engine.ports.web import ListItem, WebList
    from cyber_worker.flow import live as live_mod
    from cyber_worker.flow.live import Run

    class Web:
        def list_page(self, url):
            n = int(url.rsplit("/", 1)[1])
            items = tuple(ListItem(f"https://ex.com/v/{n}-{i}", f"视频{n}-{i}", "") for i in range(self.each))
            return WebList(url, "分类 – 某站", (items,), next=f"https://ex.com/page/{n + 1}" if n < 12 else "", page=n, last=12,
                           counts=("共 12 页",))

    r = LiveRunner(None)
    monkeypatch.setattr(sys.modules[live_mod.WebTools.__module__], "CRAWL_GAP", 0)
    Web.each = 6
    r.web, r.inbox = Web(), SimpleNamespace(downloads=tmp_path)
    run = Run("r1", "都抓下来")
    said = r._web_tool(run, "web_list", {"url": "https://ex.com/page/1", "pages": 2000}, "")
    assert said.startswith("已在后台开始：任务 list")
    job = next(iter(r._jobs.values()))
    job.thread.join(10)
    assert job.status == "done" and "抓了 12 页，一共 72 条" in job.result and "（没有下一页了）" in job.result
    assert "「共 12 页」" in job.result
    table = next(tmp_path.glob("*.csv"))
    rows = table.read_text(encoding="utf-8-sig").splitlines()
    assert rows[0].startswith("序号,标题,链接") and len(rows) == 73
    assert run.files["items"][0]["ext"] == "CSV" and r.list_file(run.files["items"][0]["id"])["path"] == str(table)
    lines = r.list_lines()
    assert "72 条" in lines[0] and "视频1-0 — https://ex.com/v/1-0" in lines[1]
    Web.each = 2  # 抓下来不多（24 条）：不存表格，直接交回
    small = LiveRunner(None)
    small.web, small.inbox = Web(), SimpleNamespace(downloads=tmp_path / "s")
    run2 = Run("r2", "都抓下来")
    small._web_tool(run2, "web_list", {"url": "https://ex.com/page/1", "pages": 2000}, "")
    job2 = next(iter(small._jobs.values()))
    job2.thread.join(10)
    assert "一共 24 条" in job2.result and "没存表格" in job2.result and not (tmp_path / "s").exists()


def test_a_finished_task_may_suggest_the_next_line_once():
    r, _, _, _ = agent_runner([D("finish", result="分析好了，是海贼王", suggest="把这个视频改名叫「海贼王 第 1 集」")])
    r.start("分析一下")
    assert wait_end(r)["suggest"] == "把这个视频改名叫「海贼王 第 1 集」"
    run = r._run
    r._suggest(run, "把这个视频改名叫「海贼王 第 1 集」")  # 提过一次了：你没接就是不要，不再提
    run.suggest = ""
    r._suggest(run, "把这个视频改名叫「海贼王 第 1 集」")
    assert run.suggest == ""


def test_a_suggestion_never_repeats_what_you_said_or_speaks_in_its_own_voice():
    r, _, _, _ = agent_runner([D("finish", result="查了两轮没查到", suggest="确实 之前搜得不够细 再深挖一轮")])
    r.start("多查一下信息")
    assert wait_end(r)["suggest"] == ""  # 助手口吻：不是你会打的字
    run = r._run
    r._suggest(run, "多查一下这些信息")  # 你刚说过的要求换个说法：不再猜
    assert run.suggest == ""
    r._suggest(run, "把查到的整理成表格")
    assert run.suggest == "把查到的整理成表格"


def test_an_answer_given_as_a_number_shows_the_picked_option():
    opts = [{"title": "我屁股太扁了", "detail": ""}, {"title": "如何用强化学习训练AI", "detail": ""}]
    r, _, _, _ = agent_runner([D("ask_user", question="你指的是哪个？", options=opts), D("finish", result="好")])
    r.start("海贼王那个视频里巴基第几分钟出场")
    assert wait_end(r)["status"] == "waiting"
    assert r.say("2")[1] is True and r.answered_as == "如何用强化学习训练AI"  # 聊天里写选的那一项，不是「2」
    talk = r.state()["talk"][0]
    assert (talk["you"], talk["shown"]) == ("2", "如何用强化学习训练AI")
    assert r.say("随便说一句")[1] is not None and r.answered_as == "随便说一句"  # 不是回答选项：照原话


def test_a_delete_confirmation_is_never_learned_as_a_habit():
    from cyber_worker.flow.live import Run
    r = LiveRunner(None)
    run = Run("r1", "把视频删了")
    confirm = [{"title": "删除", "detail": "", "danger": True}, {"title": "算了", "detail": "留着"}]
    assert r._picked(run, "确认删掉吗？", confirm, "2", "删除前确认") == "2（选的是：算了）"
    assert run.picks == []  # 每次都要你亲口定：不学「删除前确认时你要算了」
    r._picked(run, "要哪种？", [{"title": "视频分析"}, {"title": "只下载"}], "1", "只发来一个链接")
    assert run.picks == [("只发来一个链接", "视频分析", "1")]


def test_old_analyses_get_their_summaries_filled_in_while_idle(tmp_path):
    import threading

    from cyber_worker.flow.media import library
    for name in ("海贼王第一集", "海边日落"):
        folder = tmp_path / name
        folder.mkdir()
        library.save_json(folder, library.BRIEF, {"video": str(folder / "v.mp4"), "seconds": 9,
                                                  "shots": [{"index": 1, "text": "出发"}]})
    library.save_json(tmp_path / "海边日落", library.SUMMARY, {"overall": "已经有了", "parts": []})
    r = LiveRunner(None)
    r.video_dir = tmp_path
    asked = []
    r.summarize = lambda stem, rows, seconds: asked.append(stem) or {"overall": "草帽海贼团启航", "parts": []}
    assert r.backfill_summaries(threading.Event(), quiet=0, tick=0) == 1 and asked == ["v"]
    assert library.load_json(tmp_path / "海贼王第一集", library.SUMMARY)["overall"] == "草帽海贼团启航"
    assert r._brief_folder("草帽") == tmp_path / "海贼王第一集"  # 名字对不上：按内容找到唯一一个


def test_a_found_shot_comes_with_the_lines_around_it():
    from cyber_worker.flow.live import around
    brief = {"shots": [{"index": 1, "text": "家人们被黄牛骗了，"}, {"index": 2, "text": "被我妈从家里面赶出来了，"},
                       {"index": 2, "repeat": True, "text": ""}, {"index": 3, "text": "她说再找不到男朋友，以后就别回去了，"},
                       {"index": 4, "text": "不回就不回。"}, {"index": 5, "text": "进山露营"}]}
    got = around(brief, 2)  # 原因在下一句：带上前后说的话
    assert "前一句：家人们被黄牛骗了" in got and "后面接着说：她说再找不到男朋友，以后就别回去了，不回就不回。" in got
    assert "进山露营" not in got and around(brief, 99) == ""


def test_a_stretch_of_shots_carries_all_its_words():
    from cyber_worker.engine.video_find import Hit
    from cyber_worker.flow.live import span_said
    brief = {"shots": [{"index": i, "text": t} for i, t in enumerate(
        ["朋友提了三个要求，", "第一编译要快，第二要能断网跑大模型，", "第三还得能打游戏。", "所以我挑了这台。"], 1)]}
    hits = [Hit(i, 0.0, 1.0, "", brief["shots"][i - 1]["text"], "", 1.0) for i in (1, 2, 3)]
    got = span_said(hits, brief, 1)  # 要点在第二、三个镜头里：整段都给，再带上后面接着说的
    assert "第二要能断网跑大模型" in got and "第三还得能打游戏" in got and "后面接着说：所以我挑了这台" in got


def test_searching_the_current_video_for_something_it_never_mentions_says_so(tmp_path):
    from cyber_worker.flow.media import library
    music, talk = tmp_path / "音乐制作行业", tmp_path / "Lauren Tan 演讲"
    for folder, said in ((music, "AI 做的歌越来越多"), (talk, "大家叫我土豆姐")):
        folder.mkdir()
        library.save_json(folder, library.BRIEF, {"shots": [{"index": 1, "text": said}]})
    r = LiveRunner(None)
    r.video_dir = tmp_path
    note = r._guessed_video(music, "", "土豆姐")
    assert "没提到「土豆姐」" in note and "Lauren Tan 演讲" in note   # 点出提到它的那个视频
    assert r._guessed_video(music, "音乐", "土豆姐") == ""           # 写了视频：照它找，不多嘴
    assert r._guessed_video(music, "", "AI") == ""                   # 里面提到了：就是它


def test_taking_one_of_several_matching_videos_is_said_out_loud(tmp_path):
    from cyber_worker.flow.media import library
    names = ("雷神笔记本", "Mac mini 实测", "AI Agent 用什么电脑")
    for name in names:
        (tmp_path / name).mkdir()
        library.save_json(tmp_path / name, library.BRIEF, {"shots": [{"index": 1, "text": "讲电脑怎么选"}]})
    r = LiveRunner(None)
    r.video_dir = tmp_path
    run = live_module.Run(id="t1", text="讲电脑的那个视频里说了啥")
    run.candidates = ("讲电脑的", list(names))  # 这件事里按「讲电脑的」列出了三个
    note = r._other_videos(run, tmp_path / "Mac mini 实测", "Mac mini 实测")
    assert "这次找的是「Mac mini 实测」" in note and "雷神笔记本" in note and "AI Agent 用什么电脑" in note
    assert r._other_videos(run, tmp_path / "Mac mini 实测", "Mac mini 实测") == ""  # 只提醒一次
    later = live_module.Run(id="t2", text="Mac mini 实测里说了啥")  # 另一件事（或另一个帮手）：看不到上一件事的候选
    assert r._other_videos(later, tmp_path / "Mac mini 实测", "Mac mini 实测") == ""


def test_an_unrelated_question_while_a_helper_waits_is_not_taken_as_its_answer():
    from cyber_worker.engine.coordinator import Route
    opts = [{"title": "视频分析", "detail": ""}, {"title": "只下载", "detail": ""}]
    r, _, _, _ = agent_runner([D("ask_user", question="这个链接要怎么处理？", options=opts), D("finish", result="好")])
    seen = []

    def route(words, roster, history):
        seen.append((words, roster))
        return Route("answer") if "几点" in words else Route("steer", "w1")
    r._route = route
    r._chat = lambda text, history, persona: "现在下午三点"
    r.start("https://example.com/v")
    assert wait_end(r)["status"] == "waiting"
    assert r.say("现在几点了")[1] == "answered" and r.spoken == "现在下午三点"   # 别的问题：总管回，不当成回答
    assert seen[0][1][0]["asking"] == "这个链接要怎么处理？"                   # 总管知道它在等什么
    assert r.state()["status"] == "waiting" and r.state()["talk"] == []        # 问你的那个接着等
    assert r.say("2")[1] is True and len(seen) == 1                            # 回序号：一看就是回答，不问模型
    assert r.answered_as == "只下载"


def test_a_free_answer_to_a_waiting_helper_still_reaches_it_when_unsure():
    from cyber_worker.engine.coordinator import Route
    r, _, _, asked = agent_runner([D("ask_user", question="算什么？"), D("finish", result="好")])
    r._route = lambda words, roster, history: None  # 总管读不懂：当成回答
    r.say("帮我算一下")
    assert wait_end(r)["status"] == "waiting"
    assert r.say("1 加 1")[1] is True
    _until(lambda: r.state()["status"] == "done")
    assert asked[1]["steers"] == ("1 加 1",)
    r2, _, _, _ = agent_runner([D("ask_user", question="算什么？"), D("finish", result="好")])
    r2._route = lambda words, roster, history: Route("steer", "w1")
    r2.say("帮我算一下")
    assert wait_end(r2)["status"] == "waiting"
    assert r2.say("1 加 1")[1] is True


def test_stopping_all_is_the_coordinators_call_not_the_word_dou():
    from cyber_worker.engine.coordinator import Route
    said = {}

    def route(words, roster, history):
        if "别做了" in words:
            return Route("stop", roster[0]["id"], all=said.get("all", False))
        return Route("dispatch", kind="video", short="视频")
    r, gates, began = _video_runner(route)
    first = "下载这个视频 https://example.com/a"
    r.say(first)
    _until(lambda: began == [first])
    r.say("https://example.com/b")
    assert r.say("我都说了这个别做了")[1] == "stopped" and r._video_queue   # 有「都」但只停这一个：排队的照做
    _release(gates, first)
    _until(lambda: began == [first, "https://example.com/b"])
    r.say("https://example.com/c")
    said["all"] = True
    assert r.say("全都别做了")[1] == "stopped" and not r._video_queue        # 总管说全停：排队的也不做了
    _release(gates, began[1])
    _until(lambda: not r.busy())
    assert len(began) == 2


def test_picking_one_of_the_coordinators_ways_keeps_the_original_words():
    from cyber_worker.engine.coordinator import Route
    seen = []

    def route(words, roster, Route_):
        seen.append(words)
        if len(seen) == 1:
            return Route("ask", text="海贼王是哪个视频里的？",
                         options=({"title": "问 w1", "detail": ""}, {"title": "另开一个帮手查", "detail": ""}))
        return Route("dispatch", kind="desktop", short="查集数")
    r, gate, asked = _parallel_runner(route)
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    assert r.say("那个海贼王是第几集？")[1] == "asked"
    assert r.say("2")[1] == "dispatched"
    assert seen[1] == "那个海贼王是第几集？（另开一个帮手查）"          # 选项不是一件事：连同原话交出去
    assert r._workers["w2"].run.text == "那个海贼王是第几集？（另开一个帮手查）"
    assert r.say("现在几分")[1] is not None and seen[2] == "现在几分"     # 只管紧接着的那一句
    gate.set()


class _Settings:
    """软件操作的假清单：改音效成功，改不存在的项失败。"""

    def run(self, name, args, said=""):
        if args.get("key") != "play_sounds":
            raise ValueError("没有这一项")
        return {"say": "操作音效 开 → 关", "card": {"kind": "settings", "id": "c1", "rows": [], "undo": True}}

    def query(self, what):
        return ""


def test_an_app_change_with_its_answer_ends_in_one_ask():
    r, _, _, asked = agent_runner([D("app_do", action="setting.set", args={"key": "play_sounds", "value": False},
                                     answer="音效关了。")])
    r.actions = _Settings()
    r.start("把音效关了")
    st = wait_end(r)
    assert st["status"] == "done" and st["note"] == "音效关了。" and len(asked) == 1   # 改成了就交差，不再问一次


def test_an_app_change_that_fails_keeps_asking():
    r, _, _, asked = agent_runner([D("app_do", action="setting.set", args={"key": "nope"}, answer="改好了。"),
                                   D("finish", result="没有这一项设置。")])
    r.actions = _Settings()
    r.start("把那个设置关了")
    st = wait_end(r)
    assert st["note"] == "没有这一项设置。" and len(asked) == 2 and "失败" in asked[1]["done"][-1]


def test_a_side_helper_that_finished_stays_until_seen_and_left():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="查天气"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r.say("帮我查下明天的天气")
    w2 = r._workers["w2"]
    _until(lambda: w2.run.status == "done")
    cards = {w["id"]: w for w in r.state()["workers"]}
    assert set(cards) == {"w1", "w2"} and not cards["w2"]["seen"]   # 做完了先留着，没看过（页面上打勾带小圆点）
    assert r._focus == "w1"
    r.focus("w2")
    assert w2.seen and r._focus == "w2"                              # 点进去看了
    r.focus("w1")
    assert w2.merged and [w["id"] for w in r.state()["workers"]] == ["w1"]   # 看过又离开：并回主助手
    gate.set()


def test_watching_a_helper_finish_never_switches_you_away():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="查天气"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r.say("帮我查下明天的天气")
    r.focus("w2")
    _until(lambda: r._workers["w2"].run.status == "done")
    assert r._focus == "w2" and r._workers["w2"].seen               # 正看着它做完：不切走，算看过
    gate.set()


def test_a_new_task_after_everything_finished_merges_the_old_side_helpers():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="查天气"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r.say("帮我查下明天的天气")
    _until(lambda: r._workers["w2"].run.status == "done")
    gate.set()
    _until(lambda: r._workers["w1"].run.status == "done")
    assert not r._workers["w2"].seen                      # 一直没点开看
    r.start("打开计算器")                                   # 都干完了，开始新的一件
    _until(lambda: r._workers.get("w3") is not None and r._workers["w3"].run.status == "done")
    assert "w2" not in [w["id"] for w in r.state()["workers"]]   # 上一批另派的并回去了，不再留在帮手栏


def test_the_transcript_carries_when_each_task_ended():
    r, gate, asked = _parallel_runner(lambda w, roster, Route: Route("dispatch", kind="desktop", short="查天气"))
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    r.say("帮我查下明天的天气")
    _until(lambda: r._workers["w2"].run.status == "done")
    gate.set()
    _until(lambda: r._workers["w1"].run.status == "done")
    runs = {e["run"]["text"]: e for e in r.transcript() if e["kind"] == "run"}
    game, weather = runs["一直玩贪吃蛇"], runs["帮我查下明天的天气"]
    assert game["at"] < weather["at"] and weather["end"] < game["end"]   # 先开始的后做完：页面重画时天气的结果排在前面


def test_a_video_search_that_answered_the_question_ends_the_task_without_another_ask(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.engine.video_find import Hit
    from cyber_worker.flow.media import library
    folder = tmp_path / "AI抢工作"
    folder.mkdir()
    shot = {"index": 1, "start": 0.0, "end": 30.0, "image": "", "text": "失业率是5.7%"}
    library.save_json(folder, library.BRIEF, {"video": str(folder / "v.mp4"), "seconds": 60, "shots": [shot]})
    r, _, _, asked = agent_runner([D("video_find", video="AI抢工作", what="失业率", ask="是多少")])
    r.video_dir = tmp_path
    hit = Hit(1, 0.0, 30.0, "主播在讲数据", "失业率是5.7%", "", 0.9)
    r.find_moment = lambda *a, **k: SimpleNamespace(hits=[hit], total=None, answer="5.7%。", notes=[], described=0,
                                                    spans=lambda: [(0.0, 30.0, [hit])])
    r.start("那个视频里失业率是多少")
    st = wait_end(r)
    assert st["note"] == "5.7%。" and len(asked) == 1        # 搜索答出来了：直接交差，不再问模型组织一遍
    ask = D("video_find", video="AI抢工作", what="失业率", ask="是多少")
    r2, _, _, asked2 = agent_runner([ask, D("finish", result="看不出来")])
    r2.video_dir = tmp_path
    r2.find_moment = lambda *a, **k: SimpleNamespace(hits=[hit], total=None, answer="看不出来", notes=[], described=0,
                                                     spans=lambda: [(0.0, 30.0, [hit])])
    r2.start("那个视频里失业率是多少")
    wait_end(r2)
    assert len(asked2) == 2                                   # 没答出来：照常问模型


def test_a_video_search_without_an_ask_uses_your_words_as_the_question(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.engine.video_find import Hit
    from cyber_worker.flow.media import library
    folder = tmp_path / "AI抢工作"
    folder.mkdir()
    shot = {"index": 1, "start": 0.0, "end": 30.0, "image": "", "text": "失业率是5.7%"}
    library.save_json(folder, library.BRIEF, {"video": str(folder / "v.mp4"), "seconds": 60, "shots": [shot]})
    r, _, _, asked = agent_runner([D("video_find", video="AI抢工作", what="失业率")])   # 没写 ask
    r.video_dir = tmp_path
    seen = []
    hit = Hit(1, 0.0, 30.0, "主播在讲数据", "失业率是5.7%", "", 0.9)

    def find(q, *a, **k):
        seen.append(q.ask)
        return SimpleNamespace(hits=[hit], total=None, answer="5.7%。", notes=[], described=0, spans=lambda: [(0.0, 30.0, [hit])])
    r.find_moment = find
    r.start("那个视频里失业率是多少")
    st = wait_end(r)
    assert seen == ["那个视频里失业率是多少"] and st["note"] == "5.7%。" and len(asked) == 1


def test_a_number_from_an_analysed_video_summary_is_not_sent_back(tmp_path):
    from cyber_worker.flow.media import library
    folder = tmp_path / "短剧上瘾"
    folder.mkdir()
    library.save_json(folder, library.BRIEF, {"shots": []})
    library.save_json(folder, library.SUMMARY, {"overall": "博主王小七累计看了640小时短剧"})
    r, _, _, asked = agent_runner([D("finish", result="一共刷了 640 个小时。"), D("finish", result="确认不了")])
    r.video_dir = tmp_path
    r.start("讲短剧那个博主一共刷了多少个小时")
    st = wait_end(r)
    assert st["note"] == "一共刷了 640 个小时。" and len(asked) == 1   # 视频清单里的总结也算看过：不退回去重找


def test_a_hunch_is_shown_first_and_the_planner_checks_it():
    """拿不准的事：闲聊短路先说印象（页面放在你那句后面），再交给完整规划去查，规划知道刚才说了什么。"""
    from cyber_worker.engine.chat import Hunch
    asked = []

    def plan(task, building, variables, done, *a, **k):
        asked.append(tuple(done))
        return D("finish", result="查到了 是七点 刚才记错了")

    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None, agent=lambda: (display, FakeDriver()),
                   plan=plan, chat=lambda text, history, persona: Hunch("好像是六点？我查一下"))
    r.say("香山周末人多吗")
    st = wait_end(r)
    assert st["hunch"] == "好像是六点？我查一下" and st["status"] == "done"
    assert any("已经先回了用户：「好像是六点？我查一下」" in x for x in asked[0])


def test_a_chat_answer_carries_its_sticker():
    from cyber_worker.engine.chat import Said
    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None, agent=lambda: (display, FakeDriver()),
                   plan=lambda *a, **k: D("finish", result="不该走到这里"),
                   chat=lambda text, history, persona: Said("周末加班？", {"src": "/api/stickers/made/k", "alt": "想得美"}))
    r.say("老板让我周末加班")
    st = wait_end(r)
    assert st["note"] == "周末加班？" and st["sticker"]["alt"] == "想得美"
    assert "发了表情包「想得美」" in r._history[-1][1]


def test_skipping_a_model_download_says_where_to_get_it_later():
    from types import SimpleNamespace

    from cyber_worker.flow.live import Run
    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None)
    r.models = SimpleNamespace(missing=lambda keys: [SimpleNamespace(key=k, size=24_000_000, purpose="挑表情包") for k in keys])
    asked = []
    r._wait_answer = lambda run, question, options: asked.append(options) or "先不用"
    run = Run("x", "随便聊聊")
    assert r._need_models(run, ("bge",), "表情包", "这次不配表情包") is False
    assert "设置 › 功能组件" in asked[0][1]["detail"]
    assert run.steps[-1].name == "先不下载功能组件" and "设置 › 功能组件" in run.steps[-1].think


def test_a_video_named_with_other_brackets_is_still_found(tmp_path):
    from cyber_worker.flow.live import name_key
    assert name_key("【小白】新Mac mini 实测！") == name_key("「小白」新Mac mini实测!")
    folder = tmp_path / "「小白」新Mac mini Mac Studio实测！主观选购指南！"
    folder.mkdir()
    (folder / "brief.json").write_text("{}")
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), FakeLibrary(), sleep=lambda s: None)
    r.video_dir = tmp_path
    assert r._brief_folder("【小白】新Mac mini Mac Studio实测！主观选购指南！") == folder


def test_the_coordinator_names_a_helper_whose_name_was_cut_from_the_words():
    seen = []

    def route(words, roster, Route):
        seen.append(roster)
        return Route("answer", names={"w1": "玩蛇"})

    r, gate, asked = _parallel_runner(route)
    r._chat = lambda text, history, persona: "我叫小助手" if "叫" in text else None
    r.start("一直玩贪吃蛇")
    _until(lambda: "一直玩贪吃蛇" in asked)
    assert r._workers["w1"].short == "一直玩贪"  # 自己开工的：先截原话
    r.say("你叫什么")
    assert seen[0][0]["unnamed"] and r._workers["w1"].short == "玩蛇" and not r._workers["w1"].auto_short
    gate.set()


def test_picking_several_videos_on_a_page_waits_for_all_of_them_and_reports_each():
    import threading
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner, Run
    first = NS(id="a", status="choose", hint="徒步", group="",
               referer="p", choices=[{"url": "u1"}, {"url": "u2"}], page_title="徒步",
               url="page", got=0, total=0, speed=0, stage="", error="", blocked=False, _done={})
    second = NS(id="b", status="queued", hint="徒步 (2)", group="a", referer="p", error="", _done={}, got=0, total=0)
    queue = NS(items=[first], follow=lambda url, by, **kw: first, stop=lambda i: None)
    ticks = iter(range(100))

    def sleep(_):
        t = next(ticks)
        if t == 1:   # 用户挑了两个：第一个接着这一项下，第二个排在后面
            first.status, first.group = "queued", "a"
            queue.items.append(second)
        elif t == 3:
            first.status, first._done = "done", {"path": "1.mp4"}
        elif t == 5:
            second.status, second._done = "done", {"path": "2.mp4"}
    r = LiveRunner(None, sleep=sleep)
    job = NS(stop=threading.Event(), note="", step=NS(think="", progress=None))
    run = Run("r1", "下这个")
    said = r._queued_fetch(run, queue, job, "video_download", "page", lambda d: f"下好了 {d['path']}")
    assert "挑了 2 个" in said and "下好了 1.mp4" in said and "下好了 2.mp4" in said   # 两个都给模型，后面两个都分析
    rows = run.files["items"]                                                         # 下载卡片上两个都在，都下好了
    assert [x["id"] for x in rows] == ["v-a", "v-b"] and {x["status"] for x in rows} == {"done"}


def test_several_app_changes_run_at_once_into_one_card():
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner, Run
    done, merged = [], []

    def run(name, args, said=""):
        if args["name"] == "bad":
            raise ValueError("没有这个视频")
        done.append(args["name"])
        return {"say": f"删了 {args['name']}", "card": {"kind": "settings", "id": args["name"], "title": "视频删了",
                                                       "icon": "trash", "rows": [{"label": "视频", "before": args["name"]}],
                                                       "undo": True}}
    r = LiveRunner(None)
    r.actions = NS(run=run, merge=lambda a, b: merged.append((a, b)))
    job = Run("r1", "删三个")
    said = r._app_tool(job, "app_do", {"action": "video.delete", "args": {"name": "a"},
                                       "more": [{"action": "video.delete", "args": {"name": "b"}},
                                                {"action": "video.delete", "args": {"name": "bad"}},
                                                {"action": "video.delete", "args": {"name": "c"}}]})
    assert done == ["a", "b"] and "失败：没有这个视频" in said        # 出错就停，后面的不做
    assert len(job.cards) == 1 and len(job.cards[0]["rows"]) == 2 and merged == [("a", "b")]   # 一张卡片，一起撤销


def test_a_message_that_flashes_and_vanishes_is_still_reported_with_its_colour():
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, new_texts
    img = np.full((100, 300, 3), 255, np.uint8)
    img[40:50, 20:120] = (30, 30, 220)                          # 红字（BGR）
    reads = iter([{"e1": "提交"}, {"e1": "提交", "e9": "请求失败，请重试"}, {"e1": "提交", "e9": "请求失败，请重试"},
                  {"e1": "提交"}, {"e1": "提交"}, {"e1": "提交"}])
    driver = NS(elements=lambda: list(next(reads).items()), rect=lambda ref: (10.0, 35.0, 120.0, 20.0),
                geometry=lambda: NS(x=0.0, y=0.0, scale=1.0), capture=lambda: img)
    r = LiveRunner(None, sleep=lambda s: None)
    seen = {"e1": "提交"}
    assert r._settled(driver, seen) is False
    said = new_texts(seen, r._after, r._flashes)
    assert "一闪就没了：「请求失败，请重试」（红字）" in said


def test_with_change_notifications_the_screen_is_read_once_per_burst_and_waits_for_loading():
    """程序自己报变化时：一阵变化安静下来才读一次（不再隔 0.1 秒重读），网页还在加载就等它加载完，一闪就没的字照样记下。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, new_texts
    img = np.full((100, 300, 3), 255, np.uint8)
    reads = iter([{"e1": "提交", "e9": "加载中"}, {"e1": "提交", "e9": "保存好了"}])
    changes = iter([True, True, False])   # 动手后一阵变化；加载完又一阵；之后安静
    loads = iter([True, False, False])    # 第一次读时网页还在加载
    calls = []
    driver = NS(elements=lambda: (calls.append("read"), list(next(reads).items()))[1],
                next_change=lambda t: next(changes), loading=lambda: next(loads),
                rect=lambda ref: (10.0, 35.0, 120.0, 20.0), geometry=lambda: NS(x=0.0, y=0.0, scale=1.0),
                capture=lambda: img)
    r = LiveRunner(None, sleep=lambda s: None)
    seen = {"e1": "提交"}
    assert r._settled(driver, seen) is False
    assert calls == ["read", "read"]                                  # 两阵变化，读两次
    said = new_texts(seen, r._after, r._flashes)
    assert "保存好了" in said and "一闪就没了：「加载中」" in said


def test_with_change_notifications_nothing_heard_and_nothing_changed_is_the_same_screen():
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner
    driver = NS(elements=lambda: [("e1", "提交")], next_change=lambda t: False)
    r = LiveRunner(None, sleep=lambda s: None)
    assert r._settled(driver, {"e1": "提交"}) is True


def test_take_over_lends_the_window_and_hand_back_tells_the_assistant():
    from cyber_worker.flow.live import HANDED_BACK, Run
    from cyber_worker.flow.workers import Worker
    r = LiveRunner(None)
    r.handback_url = "http://127.0.0.1:9999/api/assistant/handback"
    calls = []
    driver = type("D", (), {"lend": lambda self, back: calls.append(("lend", back)) or "赛博打工人浏览器",
                            "take_back": lambda self: calls.append(("back",))})()
    w = Worker("w1", run=Run("r1", "登录示例网站"), driver=driver)
    r._workers, r._focus = {"w1": w}, "w1"
    assert r.take_over() == "赛博打工人浏览器" and w.run.taken and w.run.snapshot()["taken"]
    assert calls == [("lend", "http://127.0.0.1:9999/api/assistant/handback?worker=w1")]
    assert r.hand_back() and not w.run.taken
    assert calls[-1] == ("back",) and w.inbox.get_nowait() == HANDED_BACK   # 在等你回答的：这就是回答
    assert w.run.talk[-1]["shown"] == "✋ 交还给助手" and w.run.talk[-1]["answer"]   # 聊天里是你一句短话
    assert not r.hand_back()                                                # 没在接管：什么都不做
    w.run.status = "done"
    with pytest.raises(LiveError):
        r.take_over()


def test_secrets_are_sealed_for_the_model_and_typed_only_on_their_site():
    from cyber_worker.flow.live import Run, seal
    from cyber_worker.flow.workers import Worker
    # 短的真值只按整个词换：「12」不能把「2012」换掉一半
    assert seal(["密码 12，2012 年", {"k": ("12",)}], [("12", "密码1")]) == ["密码 {密码1}，2012 年", {"k": ("{密码1}",)}]
    assert seal("账号是 alice@example.com", [("alice@example.com", "账号1")]) == "账号是 {账号1}"
    r = LiveRunner(None)
    here = type("D", (), {"where": lambda self: ("com.cyberworker.browser", "example.com")})()
    w = Worker("w1", run=Run("r1", "登录示例网站"), driver=here)
    w.run.status = "waiting"
    r._workers, r._focus = {"w1": w}, "w1"
    assert r.give_secrets("w1", {"账号": "alice", "密码": "hunter2!", "验证码": ""}) == ["{密码1}"]
    told = w.inbox.get_nowait()
    assert "账号是「alice」" in told and "{密码1}" in told and "hunter2" not in told   # 账号照原文，密码只给代号
    talk = w.run.talk[-1]
    assert talk["answer"] and talk["secrets"] == [{"kind": "账号", "text": "alice"}, {"kind": "密码", "text": ""}]
    assert "hunter2" not in json.dumps(w.run.snapshot(), ensure_ascii=False)       # 页面上拿不到密码
    assert r._seal(("用户名 alice", "hunter2!")) == ("用户名 alice", "{密码1}")
    assert r._unseal("pw:{密码1}", here) == ("pw:hunter2!", "pw:••••••••")
    assert r._reveal("用 {密码1} 登录好了") == "用 •••••• 登录好了"
    elsewhere = type("D", (), {"where": lambda self: ("com.cyberworker.browser", "evil.example")})()
    with pytest.raises(LiveError, match=r"只能在 example\.com 上填"):
        r._unseal("{密码1}", elsewhere)
    with pytest.raises(LiveError, match=r"没有叫「密码2」"):
        r._unseal("{密码2}", here)
    with pytest.raises(LiveError):
        r.give_secrets("w1", {"密码": ""})                                         # 什么都没填


def test_a_verification_code_is_given_as_is():
    from cyber_worker.flow.live import Run
    from cyber_worker.flow.workers import Worker
    r = LiveRunner(None)
    w = Worker("w1", run=Run("r1", "登录"), driver=type("D", (), {"where": lambda self: ("b", "example.com")})())
    w.run.status = "waiting"
    r._workers, r._focus = {"w1": w}, "w1"
    assert r.give_secrets("w1", {"验证码": "4821"}) == [] and "验证码是「4821」" in w.inbox.get_nowait()


def test_a_recording_title_names_the_site_not_the_whole_link():
    from cyber_worker.flow.live import record_title
    got = record_title("打开 https://www.google.com/recaptcha/api2/demo 把这个表单提交一下")
    assert got == "打开 google.com 把这个表单提交一下"
    assert record_title("帮我查下明天的天气", "查明天的天气") == "查明天的天气"              # 总管起的短标题
    assert record_title("把" * 50) == "把" * 50                                         # 存全名，页面自己省略
    assert record_title("打开 http://127.0.0.1:8771/ 看页面") == "打开 127.0.0.1 看页面"            # 本机地址也换成网站名


def test_zoom_with_a_number_still_finds_the_place_on_the_screenshot():
    from types import SimpleNamespace as NS

    import cv2

    from cyber_worker.flow.live import Run
    img = np.zeros((200, 400, 3), np.uint8)
    driver = NS(geometry=lambda: NS(x=100.0, y=50.0, width=200.0, height=100.0, scale=2.0),
                capture=lambda: img, elements=lambda: [("e3", "小图标")])
    r = LiveRunner(None)
    hints, seen = [], []
    r.locate = lambda png, ask: hints.append(ask) or (0.1, 0.1, 0.3, 0.3)
    r.look = lambda png, ask: seen.append((cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR).shape, ask)) or "一个齿轮"
    d = type("D", (), {"args": {"target": "e3", "ask": "这是什么图标"}, "think": ""})()
    said = r._zoom(Run("r1", "看图标"), d, driver)
    assert "放大看「小图标」" in said and "一个齿轮" in said
    assert "这是什么图标" in hints[0] and "小图标" in hints[0]       # 编号只当提示，位置由截图上圈的定
    (_, w, _), ask = seen[0]
    assert ask == "这是什么图标" and w > 64 * 2                      # 截圈出的那块（至少 64 点）再放大

def test_a_hand_back_that_arrives_after_the_task_ended_is_not_a_new_task():
    from cyber_worker.flow.live import HANDED_BACK
    r = LiveRunner(None)
    spawned = []
    r._spawn = lambda text, persona: spawned.append(text)
    r._inbox.put(HANDED_BACK)
    r._inbox.put(HANDED_BACK)
    r._next(False)
    assert spawned == []


def test_zoom_without_a_number_finds_the_thing_on_the_screenshot_first():
    from types import SimpleNamespace as NS

    import cv2

    from cyber_worker.flow.live import Run
    img = np.zeros((400, 800, 3), np.uint8)
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=400.0, height=200.0, scale=2.0), capture=lambda: img)
    r = LiveRunner(None)
    asked, looked = [], []
    def shape(png):
        return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR).shape

    r.locate = lambda png, ask: asked.append(shape(png)) or (0.4, 0.4, 0.6, 0.6)
    r.look = lambda png, ask: looked.append(shape(png)) or "字母 W"
    d = type("D", (), {"args": {"ask": "中间那张图上印的字母"}, "think": ""})()
    said = r._zoom(Run("r1", "看图"), d, driver)
    assert asked == [(400, 800, 3)] and "字母 W" in said             # 先给整张截图找位置
    assert looked[0][1] > 80 * 2                                     # 再截那一块（加一圈）放大
    r.locate = lambda png, ask: None
    assert "没找到" in r._zoom(Run("r2", "看图"), d, driver)


def test_controls_are_scrolled_into_view_before_acting():
    """画面外的控件先滚进来再点：光标、录像和你看到的都在它身上。"""

    class Revealing(FakeDriver):
        def reveal(self, ref):
            self.calls.append(("reveal", ref))

    driver = Revealing(page=(("e1", "打开"),))
    r, driver, _, _ = agent_runner(_built(D("click", target="e1")), driver)
    r.start("试试")
    wait_end(r)
    assert driver.calls.index(("reveal", "e1")) < driver.calls.index(("click", "e1"))


def test_scroll_to_the_end_uses_the_driver_edge_and_says_so():
    class Edge(FakeDriver):
        def scroll_edge(self, direction, ref=None, moved=None):
            self.calls.append(("edge", direction))
            moved()
            return True

    driver = Edge(page=(("e1", "第1集"),))
    r, driver, _, asked = agent_runner(_built(D("scroll", direction="down", edge=True)), driver)
    r.start("看最新一集")
    wait_end(r)
    assert ("edge", "down") in driver.calls
    assert any("到尽头" in x and "到头了" in x for x in asked[-1]["done"])


def test_general_tools_run_through_the_driver():
    """后退、下拉框选一项、按住键：程序替它做完，回一句结果。"""

    class Rich(FakeDriver):
        def select_option(self, ref, option):
            self.calls.append(("select", ref, option))
            return option

        def hold_key(self, key, seconds):
            self.calls.append(("hold", key, seconds))

    driver = Rich(page=(("e1", "城市"),))
    r, driver, _, asked = agent_runner(_built(
        D("steps", list=[{"tool": "go_back", "args": {}},
                         {"tool": "select_option", "args": {"target": "e1", "option": "广州"}},
                         {"tool": "hold_key", "args": {"key": "Right", "seconds": 2}}])), driver)
    r.start("试试")
    wait_end(r)
    assert ("key", "cmd+[") in driver.calls
    assert ("select", "e1", "广州") in driver.calls and ("hold", "Right", 2.0) in driver.calls
    assert any("选了「广州」" in x for x in asked[-1]["done"])


def test_clipboard_is_put_back_when_the_task_ends():
    board = ["用户原来复制的"]
    driver = FakeDriver(page=(("e1", "输入框"),))
    r, driver, _, _ = agent_runner(_built(D("write_clipboard", text="一大段要粘贴的字")), driver)
    r.clipboard = (lambda: board[0], lambda t: board.__setitem__(0, t))
    r.start("试试")
    wait_end(r)
    assert board[0] == "用户原来复制的"


def test_a_web_flow_opens_its_start_url_with_the_variables_filled():
    """网页流程的起始网址带变量（搜索结果页 ?wd={关键词}）：回放时填好这次的再打开。"""
    lib, driver = FakeLibrary(), FakeDriver()
    lib.ops = ("wsyzy搜索",)
    lib.back = {"wsyzy搜索": ("x/flows/wsyzy搜索.yaml", "https://wsyzy.cc/search.html?wd={关键词}")}
    lib.replay = lambda flow_id, variables, io, gate: ("ok", "")
    r, _, _display, _asked = agent_runner([D("reuse_flow", flow="wsyzy搜索", inputs={"关键词": "海贼王"}),
                                          D("finish", result="搜到了")], driver, lib)
    r.start("搜海贼王")
    wait_end(r)
    assert ("open", "https://wsyzy.cc/search.html?wd=海贼王") in driver.calls


def test_find_by_pattern_hands_back_every_match():
    class Finder(FakeDriver):
        def find(self, text, pattern=""):
            self.calls.append(("find", text, pattern))
            self._got = [f"第{n}集$https://v/{n}.m3u8" for n in range(700, 801)]
            return len(self._got)

        def found(self):
            return self._got

    driver = Finder(page=(("e1", "第5集"),))
    r, driver, _, asked = agent_runner(_built(D("find", pattern=r"第(7\d\d|800)集")), driver)
    r.start("要700到800集的链接")
    wait_end(r)
    line = next(x for x in asked[-1]["done"] if x.startswith("找「"))
    assert "整页找到 101 处" in line and "第700集$https://v/700.m3u8" in line and "第800集$https://v/800.m3u8" in line


def test_finish_attaches_what_find_found_so_the_model_does_not_copy_it():
    class Finder(FakeDriver):
        def find(self, text, pattern=""):
            self._got = [f"第{n}集$https://v/{n}.m3u8" for n in range(700, 801)]
            return len(self._got)

        def found(self):
            return self._got

    driver = Finder(page=(("e1", "第5集"),))
    r, driver, _, asked = agent_runner(_built(D("find", pattern=r"第(7\d\d|800)集"),
                                              D("finish", result="找到 101 集，链接在下面", attach="found")), driver)
    r.start("要700到800集的链接")
    st = wait_end(r)
    assert any("attach" in x for x in asked[-1]["done"])  # 告诉模型可以让程序附上
    assert st["result"].startswith("找到 101 集，链接在下面\n\n第700集$https://v/700.m3u8")
    assert st["result"].endswith("第800集$https://v/800.m3u8")


def test_extract_hands_the_page_text_to_the_model_and_returns_the_pick():
    class Page(FakeDriver):
        def page_text(self):
            return "张三：质量差\n王五：挺好的"

    driver = Page(page=(("e1", "评论"),))
    r, driver, _, asked = agent_runner(_built(D("extract", query="说质量差的评论")), driver)
    r.extract = lambda text, query: ("张三：质量差" if "质量差" in text else "", True)
    r.start("看看哪些评论说质量差")
    wait_end(r)
    assert any("从这一页里挑「说质量差的评论」" in x and "张三：质量差" in x for x in asked[-1]["done"])


# ---------- 任务卡片（objective tracker）：目标、进度、重试、画面标注 ----------

class G(D):
    """带卡片字段的决定：goal / parts / part_done。"""

    def __init__(self, tool, goal="", parts=(), part_done=None, strategy="", **args):
        super().__init__(tool, **args)
        self.goal, self.parts, self.part_done, self.strategy = goal, tuple(parts), part_done, strategy


def test_objective_falls_back_to_your_words_then_takes_the_models_goal_and_counts_updates():
    seen = []

    class Watch(FakeDriver):
        def elements(self):
            seen.append(dict(r.state() or {}))
            return list(self.page)

    driver = Watch()
    r, driver, *_ = agent_runner(_built(G("click", goal="算一下 1 加 1", target="e1"),
                                              G("click", goal="算一下 1 加 2", target="e2")), driver)
    r.start("帮我算 https://a.com/x 一下 1 加 1")
    st = wait_end(r)
    first = next(s for s in seen if s.get("task"))
    assert first["objective"] == "帮我算 一下 1 加 1" and first["objective_n"] == 0  # 模型还没给：你的原话，去掉网址
    assert st["objective"] == "算一下 1 加 2" and st["objective_n"] == 2  # 第二次是「目标更新」


def test_parts_become_a_checklist_and_part_done_ticks_one():
    r, *_ = agent_runner(_built(G("click", goal="买菜和做饭", parts=["买菜", "做饭"], target="e1"),
                                G("click", part_done=1, target="e2")))
    r.start("先买菜再做饭")
    st = wait_end(r)
    assert st["parts"] == [{"text": "买菜", "done": True}, {"text": "做饭", "done": False}]


def test_the_card_counts_attempts_not_repeated_tries():
    """原样再点一遍不算；没起作用后换了办法才是「第 2 次尝试」。换掉的那种连同当时的结果告诉模型，别绕回去。"""
    states = []

    class Watch(FakeDriver):
        def click(self, ref):  # 点了画面不变：没起作用
            states.append(r.state()["strategy"])

    driver = Watch(page=(("e1", "确定"),))
    steps = [G("click", strategy="点确定", target="e1"), G("click", strategy="点确定", target="e1"),
             G("click", strategy="按回车", target="e1")]
    r, _, _, asked = agent_runner(_built(*steps), driver)
    r.start("点确定")
    wait_end(r)
    assert states == [{}, {}, {"n": 2, "name": "按回车"}]
    assert asked[-1]["tried"][0].startswith("点确定（") and asked[-1]["tried"][-1] == "按回车"


def test_card_progress_and_estimate_helpers():
    assert live_module.card_progress("已读 3 条", done=1, total=4, eta=90, side="找到 2 条") == {
        "main": "已读 3 条", "pct": 25, "eta": "还要 2 分钟", "side": "找到 2 条"}
    assert live_module.estimate(1, 100, since=0.0, now=10.0) is None  # 才做 1%：不估
    assert live_module.estimate(10, 100, since=0.0, now=10.0) == pytest.approx(90.0)
    assert live_module.step_progress({"pct": 40, "text": "24 / 53 MB · 还要 12 秒"}) == {
        "main": "24 / 53 MB", "pct": 40, "eta": "还要 12 秒", "side": ""}
    assert live_module.fallback_objective("看看 www.example.com 这个  页面里写了什么东西呢这个页面里写了什么东西呢呢呢") \
        == "看看 这个 页面里写了什么东西呢这个页面里写了什么东西…"


def test_extract_reports_progress_and_marks_a_pick_the_moment_it_is_found():
    class Page(FakeDriver):
        def page_text(self):
            return "张三：质量差，别买\n王五：挺好的"

        def text_bounds(self, quote, reveal=False):
            return ((1920.0 + 192, 108.0, 384.0, 54.0), "quote") if quote == "质量差，别买" else None

    driver = Page(page=(("e1", "评论"),))
    r, driver, *_ = agent_runner(_built(D("extract", query="说质量差的评论")), driver)
    shown = []
    def held(s):
        if s >= live_module.MARK_MIN:
            shown.append((s, r.state()["marks"], r.state()["progress"]["side"]))

    r._sleep = held

    def extract(text, query, on_part=None):
        on_part(1, 2, [{"quote": "质量差，别买", "note": "张三 · 说质量差"}, {"quote": "不在画面上", "note": "x"}])
        on_part(2, 2, [])
        return "张三：质量差", True

    r.extract = extract
    r.start("看看哪些评论说质量差")
    st = wait_end(r)
    (hold, marks, side), = shown  # 挑中的那一刻就标；画面上找不到的那条不标、照样计数
    assert marks == [{"id": 1, "box": (0.1, 0.1, 0.2, 0.05), "kind": "quote", "lines": [], "n": 1, "text": "张三 · 说质量差"}]
    assert side == "找到 1 条" and hold == live_module.reading_time("质量差，别买", "张三 · 说质量差")
    assert st["progress"]["main"] == "已读 2 / 2 行" and st["progress"]["side"] == "找到 2 条" and st["marks"] == []


def test_reading_time_grows_with_the_text():
    assert live_module.reading_time("短") == live_module.MARK_MIN
    assert live_module.reading_time("x" * 170) == pytest.approx(11.0)  # 170 个字母 ÷ 17 + 1
    assert live_module.reading_time("字" * 500) == live_module.MARK_MAX


def test_marks_clear_when_the_next_step_begins():
    class Page(FakeDriver):
        def page_text(self):
            return "张三：质量差"

        def text_bounds(self, quote, reveal=False):
            return ((1920.0, 0.0, 100.0, 20.0), "box")

    driver = Page(page=(("e1", "评论"), ("e2", "下一页")))
    r, driver, *_ = agent_runner(_built(D("extract", query="差评"), D("click", target="e2")), driver)
    r.extract = lambda text, query, on_part=None: (on_part(1, 1, [{"quote": "质量差", "note": "张三"}]), ("张三", True))[1]
    r.start("挑差评")
    st = wait_end(r)
    assert st["marks"] == []  # 点了下一页：标注不追着跑


def test_window_box_follows_the_program_window():
    class Framed(FakeDriver):
        def frame(self):
            return (1920.0 + 480, 270.0, 960.0, 540.0)

    r, *_ = agent_runner(_built(D("click", target="e1")), Framed())
    r.start("点一下")
    st = wait_end(r)
    assert st["window"] == (0.25, 0.25, 0.5, 0.5)


def test_read_progress_guesses_the_total_and_time_from_the_scrollbar():
    assert live_module.read_progress(12, None, since=0.0, now=10.0) == {"main": "已读 12 条", "pct": None, "eta": "", "side": ""}
    got = live_module.read_progress(100, 0.25, since=0.0, now=30.0)
    assert got == {"main": "已读 100 / 约 400 条", "pct": 25, "eta": "还要 2 分钟", "side": ""}
    assert live_module.read_progress(400, 1.0, since=0.0, now=30.0)["main"] == "已读 400 条"


def test_after_extract_the_picks_are_scrolled_into_view_and_marked_one_by_one():
    revealed = []

    class Page(FakeDriver):
        def page_text(self):
            return "张三：质量差\n李四：用两天就坏了"

        def text_bounds(self, quote, reveal=False):
            revealed.append((quote, reveal))
            return ((1920.0, 0.0, 192.0, 54.0), "quote", [(1920.0, 0.0, 192.0, 27.0), (1920.0, 27.0, 96.0, 27.0)])

    driver = Page(page=(("e1", "评论"),))
    r, driver, *_ = agent_runner(_built(D("extract", query="差评")), driver)
    marked = []
    r._sleep = lambda s: marked.append(r.state()["marks"][0]) if s >= live_module.MARK_MIN else None
    r.extract = lambda text, query, on_part=None: (on_part(1, 2, [{"quote": "质量差", "note": "张三"}]),
                                                   on_part(2, 2, [{"quote": "用两天就坏了", "note": "李四"}]), ("两条", True))[2]
    r.start("挑差评")
    wait_end(r)
    assert revealed == [("质量差", True), ("用两天就坏了", True)]  # 每一段挑中的当场滚过去标
    assert [m["n"] for m in marked] == [1, 2]
    assert marked[0]["lines"] == [(0.0, 0.0, 0.1, 0.025), (0.0, 0.025, 0.05, 0.025)]  # 每一行一条荧光


def test_the_page_scrolls_along_while_the_model_reads_it():
    went = []

    class Page(FakeDriver):
        def page_text(self):
            return "一\n二\n三\n四"

        def scroll_to(self, direction, where, ref=None):
            went.append(where)
            return True

    r, *_ = agent_runner(_built(D("extract", query="差评")), Page(page=(("e1", "评论"),)))
    r.extract = lambda text, query, on_part=None: (on_part(2, 4, []), on_part(4, 4, []), ("", True))[2]
    r.start("挑差评")
    wait_end(r)
    assert went == [0.0, 0.5, 1.0]  # 先回到顶上，读到一半滚到一半


def test_picks_on_the_same_screen_are_marked_together_and_counted_one_by_one():
    class Page(FakeDriver):
        def page_text(self):
            return "甲\n乙\n丙"

        def text_bounds(self, quote, reveal=False):
            return ((1920.0, 0.0, 100.0, 20.0), "quote") if quote in ("甲差", "乙差") else None

    r, *_ = agent_runner(_built(D("extract", query="差评")), Page(page=(("e1", "评论"),)))
    shown = []

    def held(s):
        if s >= live_module.MARK_MIN:
            st = r.state()
            shown.append(([m["n"] for m in st["marks"]], st["progress"]["side"]))
            marked_ids.extend(st["marks"])

    marked_ids = []
    r._sleep = held
    r.extract = lambda text, query, on_part=None: (on_part(3, 3, [{"quote": q, "note": q} for q in ("甲差", "乙差", "丙差")]),
                                                   ("三条", True))[1]
    r.start("挑差评")
    st = wait_end(r)
    assert shown == [([1, 2], "找到 2 条")]  # 同一屏的两条一起标；数字和标出来的一致
    assert [m["id"] for m in marked_ids] == [1, 2]  # 第二条接在后面：第一条编号不变，页面上不会闪
    assert st["progress"]["side"] == "找到 3 条"


def test_marks_are_cleared_before_the_page_scrolls_to_the_next_pick():
    left_on = []

    class Page(FakeDriver):
        def page_text(self):
            return "甲\n乙"

        def text_bounds(self, quote, reveal=False):
            if reveal:
                left_on.append(list(r.state()["marks"]))  # 滚动开始时画面上还挂着什么
                return ((1920.0, 0.0, 100.0, 20.0), "quote")
            return None  # 不在同一屏：一条一批

    r, *_ = agent_runner(_built(D("extract", query="差评")), Page(page=(("e1", "评论"),)))
    two = [{"quote": "甲差", "note": "甲"}, {"quote": "乙差", "note": "乙"}]
    r.extract = lambda text, query, on_part=None: (on_part(2, 2, two), ("两条", True))[1]
    r.start("挑差评")
    wait_end(r)
    assert left_on == [[], []]  # 第二条滚过去之前，第一条的荧光、便签已经收掉


def test_found_goes_up_together_with_the_label():
    during = []

    class Page(FakeDriver):
        def page_text(self):
            return "甲"

        def text_bounds(self, quote, reveal=False):
            if reveal:
                during.append(r.state()["progress"]["side"])  # 还在滚：「找到」还不能先变
            return ((1920.0, 0.0, 100.0, 20.0), "quote")

    r, *_ = agent_runner(_built(D("extract", query="差评")), Page(page=(("e1", "评论"),)))
    r.extract = lambda text, query, on_part=None: (on_part(1, 1, [{"quote": "甲差", "note": "甲"}]), ("一条", True))[1]
    r.start("挑差评")
    st = wait_end(r)
    assert during == ["找到 0 条"] and st["progress"]["side"] == "找到 1 条"


def test_every_real_operation_is_recorded_for_the_sounds():
    class Ops(FakeDriver):
        on_op = None

        def click(self, ref):
            self.on_op("click", {})
            super().click(ref)

        def type_char(self, ch):
            self.on_op("type", {"text": ch})
            super().type_char(ch)

    r, *_ = agent_runner(_built(D("click", target="e1"), D("type", text="12")), Ops())
    r.start("点一下再输入12")
    st = wait_end(r)
    assert [(o["kind"], o.get("text")) for o in st["ops"]] == [("click", None), ("type", "1"), ("type", "2")]
    assert [o["n"] for o in st["ops"]] == [1, 2, 3] and "t" not in st["ops"][0]  # 页面按编号只放新的


def test_zoomed_text_goes_to_the_small_reader_first_and_only_unsure_reads_go_to_the_model():
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import _own_box, _sure_text
    sure = [NS(text="4948", score=0.97, x=10, y=10, w=80, h=30)]
    assert _sure_text(lambda img: sure, None) == "4948"
    unsure = [NS(text="49A8", score=0.6, x=10, y=10, w=80, h=30)]               # 歪扭的验证码：没把握，交给模型
    assert _sure_text(lambda img: unsure, None) == ""
    geo = NS(x=100.0, y=100.0, width=1000.0, height=800.0)
    small = NS(rect=lambda ref: (600.0, 500.0, 100.0, 40.0))
    assert _own_box(small, "e3", geo) == (0.5, 0.5, 0.6, 0.55)                    # 程序知道在哪：不用模型圈
    big = NS(rect=lambda ref: (100.0, 100.0, 1000.0, 700.0))
    assert _own_box(big, "e1", geo) is None                                      # 一大块区域：让模型在图上圈


def test_a_first_burst_that_changed_no_text_keeps_waiting_for_the_page_that_comes_after():
    """点完先来一阵无关的变化（焦点框），字没变：接着等，新网页出来了才算结果，不说「画面没有变化」。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner
    reads = iter([{"e1": "76 comments"}, {"e9": "wcfields 48 minutes ago"}, {"e9": "wcfields 48 minutes ago"}])
    changes = iter([True, True, False])
    driver = NS(elements=lambda: list(next(reads).items()), next_change=lambda t: next(changes),
                loading=lambda: False, rect=lambda ref: None, geometry=lambda: NS(x=0.0, y=0.0, scale=1.0),
                capture=lambda: None)
    r = LiveRunner(None, sleep=lambda s: None)
    assert r._settled(driver, {"e1": "76 comments"}) is False
    assert "e9" in r._after


def test_click_look_enlarges_the_area_then_clicks_every_match_at_its_screen_position():
    """按看到的点：先圈出那一块、放大，再一次圈出所有符合的，换回屏幕上的点一个个点下去。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    clicks = []
    driver = NS(geometry=lambda: NS(x=100.0, y=50.0, width=800.0, height=600.0, scale=2.0),
                capture=lambda: np.zeros((1200, 1600, 3), np.uint8), elements=lambda: [("e1", "确认")],
                click_at=lambda x, y: clicks.append((round(x), round(y))), rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.25, 0.25, 0.75, 0.75)                  # 那一块：窗口中间一半
    r.locate_all = lambda png, what, skip=(): [(0.0, 0.0, 0.1, 0.1), (0.9, 0.9, 1.0, 1.0)]
    d = NS(tool="click_look", args={"look": "有汽车的图片", "all": True}, think="")
    said = r._click_look(Run("r1", "选出汽车"), d, driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "点了 2 处" in said
    # 那一块 = 窗口里 (200-12, 150-12) 起、宽 400+24、高 300+24 的点；框中心 5% / 95% 处
    assert clicks == [(100 + 188 + round(0.05 * 424), 50 + 138 + round(0.05 * 324)),
                      (100 + 188 + round(0.95 * 424), 50 + 138 + round(0.95 * 324))]


def test_click_look_never_clicks_a_spot_twice_unless_asked_and_tells_the_model_where_it_clicked():
    """选图验证提示少选一张：再找时圈回已经选上的那张也不点（再点会取消），并把点过的位置告诉模型。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    clicks, told = [], []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0),
                capture=lambda: np.zeros((600, 800, 3), np.uint8), elements=lambda: [("e1", "确认")],
                click_at=lambda x, y: clicks.append((round(x), round(y))), rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.0, 0.0, 1.0, 1.0)
    found = iter([[(0.1, 0.1, 0.2, 0.2), (0.5, 0.5, 0.6, 0.6)], [(0.1, 0.1, 0.2, 0.2), (0.8, 0.8, 0.9, 0.9)],
                  [(0.1, 0.1, 0.2, 0.2)]])
    r.locate_all = lambda png, what, skip=(): (told.append(list(skip)), next(found))[1]
    job = Run("r1", "选出汽车")
    d = NS(tool="click_look", args={"look": "有汽车的图片", "all": True}, think="")
    r._click_look(job, d, driver, (0.0, 0.0, 1920.0, 1080.0))
    said = r._click_look(job, d, driver, (0.0, 0.0, 1920.0, 1080.0))
    assert len(clicks) == 3 and "点了 1 处" in said and "跳过 1 处" in said       # 圈回点过的那张：不点
    assert told[0] == [] and len(told[1]) == 2                                  # 第二次告诉模型点过的两处
    again = NS(tool="click_look", args={"look": "有汽车的图片", "again": True}, think="")
    r._click_look(job, again, driver, (0.0, 0.0, 1920.0, 1080.0))
    assert len(clicks) == 4                                                     # 明说 again：照点（取消选中）


def test_click_look_judges_each_click_by_whether_that_spot_changed_on_screen():
    """以画面为准：点的那一块没变 = 没点上，不记成点过（下次还能点）；变了才记。不看选中长什么样。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    clicks = []
    took = iter([False, True])
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0),
                capture=lambda: np.zeros((600, 800, 3), np.uint8), elements=lambda: [("e1", "确认")],
                click_at=lambda x, y: clicks.append((round(x), round(y))), rect=lambda ref: None,
                next_change=lambda t: True, changed_at=lambda rect: next(took))
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.0, 0.0, 1.0, 1.0)
    r.locate_all = lambda png, what, skip=(): [(0.1, 0.1, 0.2, 0.2), (0.5, 0.5, 0.6, 0.6)]
    job = Run("r1", "选出汽车")
    said = r._click_look(job, NS(tool="click_look", args={"look": "汽车", "all": True}, think=""), driver,
                         (0.0, 0.0, 1920.0, 1080.0))
    assert "1 处点了那一块没有变化" in said and len(job.pressed) == 1      # 没变的那处没记
    assert abs(job.pressed[0][0] - 440) < 1                                # 记的是变了的那处


def test_a_spot_clicked_before_counts_again_once_its_picture_was_replaced():
    """选错了换一批新图：同一个位置已经是另一张图，点过的记录作废，照样能点。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    shots = {"img": np.zeros((600, 800, 3), np.uint8)}
    clicks = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0),
                capture=lambda: shots["img"], elements=lambda: [("e1", "确认")],
                click_at=lambda x, y: clicks.append((round(x), round(y))), rect=lambda ref: None,
                next_change=lambda t: True, changed_at=lambda rect: True)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (0.0, 0.0, 1.0, 1.0)
    r.locate_all = lambda png, what, skip=(): [(0.1, 0.1, 0.2, 0.2)]
    job, d = Run("r1", "选出汽车"), NS(tool="click_look", args={"look": "汽车", "all": True}, think="")
    r._click_look(job, d, driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "都是这件事里点过的" in r._click_look(job, d, driver, (0.0, 0.0, 1920.0, 1080.0))   # 同一张：不再点
    shots["img"] = np.full((600, 800, 3), 200, np.uint8)                                      # 换了一批图
    assert "点了 1 处" in r._click_look(job, d, driver, (0.0, 0.0, 1920.0, 1080.0)) and len(clicks) == 2


def test_drag_look_aligns_the_moving_piece_with_the_gap_by_its_outline_and_releases_there():
    """按看到的拖：拖滑块，拼图块跟着动；缺口位置按拼图块的轮廓比对找准（模型框的差几像素），拖过去再松手。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    img = np.full((400, 600, 3), 200, np.uint8)
    for x0 in (40, 400):                                       # 拼图块在 40，缺口（一样的轮廓）在 400
        cv2.rectangle(img, (x0, 100), (x0 + 50, 150), (30, 30, 30), 2)
        cv2.circle(img, (x0 + 50, 125), 8, (30, 30, 30), 2)
    events = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0), capture=lambda: img,
                elements=lambda: [("e1", "验证")], mouse_event=lambda kind, x, y: events.append((kind, round(x), round(y))),
                rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    # 模型框的：滑块、缺口（偏了 6 像素）、拼图块
    r.locate_many = lambda png, names: [(0.05, 0.8, 0.12, 0.88), ((406 - 12) / 600, 88 / 400, (470) / 600, 162 / 400),
                                        ((40 - 12) / 600, 88 / 400, (40 + 70) / 600, 162 / 400)]
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "按轮廓对准" in said
    down, up = events[0], events[-1]
    assert down[0] == "down" and up[0] == "up" and abs((up[1] - down[1]) - 360) <= 1   # 拼图块 40 → 缺口 400


def test_drag_look_lets_go_and_says_so_when_the_thing_did_not_follow():
    """按住拖了几下，要动的那块画面没变：没按在能拖的东西上，马上松开，告诉模型换个地方按。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    events = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: np.zeros((400, 600, 3), np.uint8), elements=lambda: [("e1", "验证")],
                mouse_event=lambda kind, x, y: events.append(kind), rect=lambda ref: None,
                next_change=lambda t: False, changed_at=lambda rect: False)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = lambda png, names: [(0.05, 0.8, 0.12, 0.88), (0.6, 0.2, 0.7, 0.4), (0.05, 0.2, 0.15, 0.4)]
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "没跟着动" in said and events[0] == "down" and events[-1] == "up" and events.count("drag") < 10


def test_a_thing_seen_moving_only_sideways_is_aimed_along_its_line_even_if_the_model_boxed_elsewhere():
    """拖时看到它只横着动：只在它那条线上找形状吻合的位置，模型框到别的高度、形状一样的地方也不去（到不了）。"""
    import cv2
    import numpy as np

    from cyber_worker.flow.live import _fit_into
    img = np.full((400, 600, 3), 200, np.uint8)
    for x0, y0 in ((40, 100), (400, 100), (250, 260)):          # 拼图块、真缺口（同一行）、假坑（低一截）
        cv2.rectangle(img, (x0, y0), (x0 + 50, y0 + 50), (30, 30, 30), 2)
        cv2.circle(img, (x0 + 50, y0 + 25), 8, (30, 30, 30), 2)
    patch = img[88:162, 28:110].copy()
    x, y = _fit_into(img, patch, (28, 88, 110, 162), (238, 248, 320, 322), free=(True, False))  # 模型框的是低一截的
    assert abs(x - 429) <= 2 and abs(y - 125) <= 2                          # 真缺口的中心（不是低一截的假坑）


def test_drag_look_finds_the_real_piece_by_what_moved_when_the_model_picked_a_lookalike():
    """形状一样的假坑被模型认成了拼图块：按住挪一小段，看谁整块跟着挪了同样的距离，那才是拼图块，按它对准真缺口。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    from cyber_worker.flow.live import PROBE, LiveRunner, Run

    def draw(piece_x):
        img = np.full((400, 600, 3), 200, np.uint8)
        cv2.rectangle(img, (250, 260), (300, 310), (30, 30, 30), 2)            # 假坑：形状一样、低一截
        cv2.circle(img, (300, 285), 8, (30, 30, 30), 2)
        cv2.rectangle(img, (400, 100), (450, 150), (30, 30, 30), 2)            # 真缺口：和拼图块同一行
        cv2.circle(img, (450, 125), 8, (30, 30, 30), 2)
        cv2.rectangle(img, (piece_x, 100), (piece_x + 50, 150), (240, 120, 40), -1)   # 拼图块（实心，会动）
        cv2.rectangle(img, (piece_x, 100), (piece_x + 50, 150), (30, 30, 30), 2)
        cv2.circle(img, (piece_x + 50, 125), 8, (30, 30, 30), 2)
        return img
    state = {"x": 40}
    events = []

    def mouse(kind, x, y):
        events.append((kind, round(x), round(y)))
        if kind == "drag":
            state["x"] = 40 + round(x - events[0][1])                        # 拼图块跟着把手横着走
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: draw(state["x"]), elements=lambda: [("e1", "验证")], mouse_event=mouse,
                rect=lambda ref: None, next_change=lambda t: True, changed_at=lambda rect: True,
                changed_boxes=lambda: [(32.0, 88.0, 50 + 24 + 24.0, 74.0), (30.0, 340.0, 60.0, 40.0)])
    r = LiveRunner(None, sleep=lambda s: None)
    # 模型：把手对、缺口对，拼图块认成了低一截的假坑
    r.locate_many = lambda png, names: [(30 / 600, 340 / 400, 90 / 600, 380 / 400), (390 / 600, 90 / 400, 470 / 600, 160 / 400),
                                        (240 / 600, 250 / 400, 320 / 600, 320 / 400)]
    r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                       think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert events[-1][0] == "up" and abs((events[-1][1] - events[0][1]) - 360) <= 3 and PROBE > 0


def test_drag_look_regrabs_the_handle_itself_when_pressing_moved_nothing():
    """按在了滑轨的字上，什么都没跟着动：程序松开，自己再找能按住的把手，按住接着拖，不交回给模型。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    events = []
    pressed = lambda: sum(e[0] == "down" for e in events)  # noqa: E731
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: np.full((400, 600, 3), 200, np.uint8), elements=lambda: [("e1", "验证")],
                mouse_event=lambda kind, x, y: events.append((kind, round(x), round(y))), rect=lambda ref: None,
                next_change=lambda t: True, changed_at=lambda rect: True,
                changed_boxes=lambda: [] if pressed() < 2 else None)  # 第一次按住：往哪边挪都没东西动
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = lambda png, names: [(0.4, 0.85, 0.6, 0.95), (0.6, 0.2, 0.7, 0.4), (0.05, 0.2, 0.15, 0.4)]
    asked = []
    r.locate = lambda png, ask: (asked.append(ask), (0.0, 0.85, 0.08, 0.95))[1]          # 把手在滑轨最左边
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑轨", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    downs = [e for e in events if e[0] == "down"]
    assert len(downs) == 2 and downs[1][1] == 24 and "把手" in asked[0] and "没跟着动" not in said


def test_a_piece_that_only_moves_sideways_ignores_a_look_alike_hole_at_another_height():
    """滑块只能横着拖：模型把另一高度、形状一样的假坑当成目标，也只在拼图块这一行里找真缺口。"""
    import cv2
    import numpy as np

    from cyber_worker.flow.live import _fit_into, _piece
    rng = np.random.default_rng(3)
    img = cv2.GaussianBlur(rng.integers(0, 255, (360, 640, 3), dtype=np.uint8), (0, 0), 3)
    shape = np.array([[0, 0], [24, 0], [30, -8], [36, 0], [60, 0], [60, 24], [68, 30], [60, 36], [60, 60], [0, 60]])

    def outline(x, y):
        cv2.polylines(img, [np.add(shape, (x, y))], True, (255, 255, 255), 2, cv2.LINE_AA)
    outline(10, 150)                      # 拼图块（左边）
    outline(420, 150)                     # 真缺口：同一行
    outline(250, 40)                      # 假坑：一样的形状，高度不同
    mover = (6, 138, 82, 214)
    patch = _piece(img, mover)
    fake = (246, 28, 322, 104)
    aim = _fit_into(img, patch, mover, fake, (True, False))
    assert aim is not None and abs(aim[0] - (420 + 34)) <= 6 and abs(aim[1] - 176) <= 6


def test_pressing_moves_only_toward_the_target_never_around():
    """按住以后只朝目标拖出头一小段（就是正式拖动的开头）：不往别的方向试、不上下晃；没东西跟着动就交回 False（松开重找）。"""
    from types import SimpleNamespace as NS

    import numpy as np

    import cyber_worker.flow.agent.tools.look as look_tools
    from cyber_worker.flow.live import PROBE, LiveRunner
    frame = np.zeros((400, 600, 3), np.uint8)
    r = LiveRunner(None, sleep=lambda s: None)
    drags = []
    old = look_tools._human_drag
    look_tools._human_drag = lambda d, sleep, x, y, ddx, ddy, **k: drags.append((round(ddx), round(ddy))) or (x + ddx, y + ddy)
    try:
        still = NS(changed_boxes=lambda: [], capture=lambda: frame, next_change=lambda t: True)
        assert r._probe_mover(still, frame, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, -100.0, -200.0, (0, 360, 60, 400)) is False
        assert len(drags) == 2 and drags[0][0] < 0 and drags[0][1] < 0          # 朝左上（目标那边）推不动，
        assert drags[1][0] > 0 and drags[1][1] > 0                                 # 反过来推一下，也不动才交回 False
        drags.clear()
        r._moved_block = lambda *a: ((PROBE, 0.0), (10, 100, 70, 160))
        moves = NS(changed_boxes=lambda: [(10.0, 100.0, 120.0, 60.0)], capture=lambda: frame, next_change=lambda t: True)
        got = r._probe_mover(moves, frame, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, 360.0, 0.0, (0, 360, 60, 400))
    finally:
        look_tools._human_drag = old
    assert drags == [(round(PROBE), 0)]                                            # 横着朝目标，没有上下晃
    _, _, trans, box, _, free = got
    assert trans == (PROBE, 0.0) and free == (True, False) and box == (10, 100, 70, 160)


def test_a_game_highlight_flashes_where_it_happened_in_the_game_window():
    """游戏控制器报高光在窗口里的哪儿（0–1）：画面上在那个位置闪一下，换算到整块屏。"""
    from cyber_worker.flow.live import MOMENT_R, LiveRunner, Run
    r, run = LiveRunner(None, sleep=lambda s: None), Run("r1", "玩贪吃蛇")
    run.window = (0.25, 0.1, 0.5, 0.8)
    r._moment_mark(run, [0.5, 0.5], "新纪录 30")
    (m,) = run.marks
    assert m["kind"] == "moment" and m["text"] == "新纪录 30"
    assert abs(m["box"][0] + MOMENT_R - 0.5) < 1e-3 and abs(m["box"][1] + MOMENT_R - 0.5) < 1e-3
    run.window = None
    r._moment_mark(run, [0.5, 0.5], "再来")
    assert run.marks == [m]  # 不知道窗口在哪：不标


def test_it_rereads_the_task_only_when_the_question_on_screen_changed():
    """题目那块没变就照旧做；同一个控件上的那句要求换了（验证码换了要求）才重新审题，原样再做拦一次，坚持就放行。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import _Reread
    pick = NS(tool="click_look", args={"look": "有汽车的图片", "all": True})
    before = [("e1", "请选择所有包含汽车的图片"), ("e2", "验证"), ("e3", "剩余 30 秒")]
    r = _Reread()
    r.acted(pick, before)
    assert r.review([("e1", "请选择所有包含汽车的图片"), ("e2", "验证"), ("e3", "剩余 28 秒")]) is None  # 只有计时变了
    assert r.hold(pick) is None
    r.acted(pick, before)
    note = r.review([("e1", "请选择所有包含红绿灯的图片"), ("e2", "验证"), ("e4", "验证失败，请重试")])
    assert "包含汽车" in note and "包含红绿灯" in note
    assert r.hold(pick)  # 照旧题原样再来：拦下
    assert r.hold(pick) is None  # 还坚持：放行
    r.acted(pick, before)
    r.review([("e1", "请选择所有包含红绿灯的图片"), ("e2", "验证")])
    assert r.hold(NS(tool="zoom", args={"ask": "题目写的什么"})) is None and r.hold(pick) is None  # 先看过了：放行
    page = [(f"e{i}", f"第 {i} 条新闻标题在这里") for i in range(10)]
    r.acted(NS(tool="click", args={"ref": "e9"}), page)
    assert r.review([(f"e{i}", f"另一页的第 {i} 条标题") for i in range(10)]) is None  # 整页换了：不算换题


def test_click_chars_by_the_small_reader_first_and_hand_over_when_unsure():
    """「依次点击：花 火 天」：认字小模型每个字正好认出一处、有把握就直接按顺序给位置；认不全、认出两处、没把握、
    要点的不是单个字（汽车、房子），都交给大模型看图做题（None）。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import _chars_by_ocr
    img = np.zeros((200, 400, 3), np.uint8)
    box = lambda t, x, y, s=0.95: NS(text=t, x=x, y=y, w=20.0 * len(t), h=20.0, score=s)  # noqa: E731
    ocr = lambda im: [box("天", 300, 100), box("花", 40, 20), box("火日", 200, 50)]  # noqa: E731
    got = _chars_by_ocr(ocr, img, "请依次点击：花 火 天")
    assert [w for w, _ in got] == ["花", "火", "天"]
    assert got[1][1] == (200 / 400, 50 / 200, 220 / 400, 70 / 200)  # 「火日」框里的第一个字
    assert _chars_by_ocr(lambda im: [box("花", 40, 20), box("火", 200, 50)], img, "请依次点击：花 火 天") is None
    assert _chars_by_ocr(lambda im: [box("花", 40, 20), box("花", 90, 20), box("火", 200, 50), box("天", 300, 100)],
                         img, "请依次点击：花 火 天") is None
    assert _chars_by_ocr(lambda im: [box("花", 40, 20, 0.5), box("火", 200, 50), box("天", 300, 100)],
                         img, "请依次点击：花 火 天") is None
    assert _chars_by_ocr(ocr, img, "请依次点击：汽车、房子、苹果") is None


def test_the_moved_piece_is_found_even_on_a_busy_static_background():
    """满屏杂色背景上拼图块挪了 24 像素：不动的背景不能把「整块挪了」压成「没动」。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner
    rng = np.random.default_rng(5)
    noise = rng.integers(0, 255, (225 // 5 + 1, 400 // 5 + 1, 3), dtype=np.uint8).repeat(5, 0).repeat(5, 1)[:225, :400]
    piece = rng.integers(0, 255, (50, 50, 3), dtype=np.uint8)
    was, now = noise.copy(), noise.copy()
    was[80:130, 20:70] = piece
    now[80:130, 44:94] = piece
    got = LiveRunner._moved_block(was, now, NS(x=0.0, y=0.0, scale=1.0), [(0.0, 60.0, 140.0, 90.0)], (0, 200, 40, 225))
    assert got is not None and abs(got[0][0] - 24) <= 1 and abs(got[0][1]) <= 1


def _slider_world():
    """滑块世界：拼图块（实心、跟着把手横着走）在 x=40，同一行 400 处是真缺口；按住挪时画面上那块整块跟着动。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    def draw(piece_x):
        img = np.full((400, 600, 3), 200, np.uint8)
        cv2.rectangle(img, (400, 100), (450, 150), (30, 30, 30), 2)
        cv2.circle(img, (450, 125), 8, (30, 30, 30), 2)
        cv2.rectangle(img, (piece_x, 100), (piece_x + 50, 150), (240, 120, 40), -1)
        cv2.rectangle(img, (piece_x, 100), (piece_x + 50, 150), (30, 30, 30), 2)
        cv2.circle(img, (piece_x + 50, 125), 8, (30, 30, 30), 2)
        return img
    state, events = {"x": 40}, []

    def mouse(kind, x, y):
        events.append((kind, round(x), round(y)))
        if kind == "drag":
            state["x"] = 40 + round(x - events[0][1])
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: draw(state["x"]), elements=lambda: [("e1", "验证")], mouse_event=mouse,
                rect=lambda ref: None, next_change=lambda t: True, changed_at=lambda rect: True,
                changed_boxes=lambda: [(32.0, 88.0, 50 + 24 + 24.0, 74.0), (30.0, 340.0, 60.0, 40.0)])
    return driver, events


ON_PIECE = (30 / 600, 90 / 400, 100 / 600, 160 / 400)   # 「目标」框在了要挪的那块自己身上
REAL_GAP = (390 / 600, 90 / 400, 470 / 600, 160 / 400)


@pytest.mark.parametrize(("piece_box", "goal"), [((28 / 600, 88 / 400, 110 / 600, 162 / 400), ON_PIECE), (None, REAL_GAP)])
def test_drag_look_ignores_a_target_on_the_moving_thing_and_a_moving_thing_it_could_not_find(piece_box, goal):
    """模型把要挪的那块自己框成了目标，或者没认出要挪的那块：按住朝目标拖的头一段看谁跟着动，按它找到该去的位置。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner, Run
    driver, events = _slider_world()
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = lambda png, names: [(30 / 600, 340 / 400, 90 / 600, 380 / 400), goal, piece_box]
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "没找到" not in said
    assert events[-1][0] == "up" and abs((events[-1][1] - events[0][1]) - 360) <= 3


def test_a_drag_is_kept_going_when_something_moves_even_if_the_model_picked_the_wrong_moving_thing():
    """模型把不动的地方认成了要动的那块：那块没变，但按下那一点以外有东西跟着走了（把手自己），就是拖住了，不半路松手。"""
    from types import SimpleNamespace as NS

    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    img = np.full((400, 600, 3), 200, np.uint8)
    events = []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0), capture=lambda: img,
                elements=lambda: [("e1", "验证")], mouse_event=lambda kind, x, y: events.append((kind, round(x), round(y))),
                rect=lambda ref: None, next_change=lambda t: True, changed_at=lambda rect: False,
                changed_boxes=lambda: [(30.0, 340.0, 140.0, 40.0)])          # 把手从 30 走到了 170：超出了按下那一点
    r = LiveRunner(None, sleep=lambda s: None)
    r._probe_mover = lambda *a: None                                         # 试挪看不出是哪块
    r.locate_many = lambda png, names: [(30 / 600, 340 / 400, 90 / 600, 380 / 400), (390 / 600, 90 / 400, 470 / 600, 160 / 400),
                                        (240 / 600, 250 / 400, 320 / 600, 320 / 400)]   # 「拼图块」框在了不动的地方
    said = r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                              think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert "没跟着动" not in said and events[-1][0] == "up"


def test_pressing_measures_how_far_a_thing_moved_even_when_only_its_edge_was_reported_as_changed():
    """挪前挪后里面颜色差不多的东西，变化检测只报出它的一条边：按手挪的距离放宽了再量，量得出整块挪了多少、只横着动。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    import cyber_worker.flow.agent.tools.look as look_tools
    from cyber_worker.flow.live import PROBE, LiveRunner
    rng = np.random.default_rng(0)
    ground = cv2.GaussianBlur(rng.integers(0, 255, (400, 600, 3), dtype=np.uint8), (0, 0), 6)   # 像照片：有起伏、不是满屏噪点

    def draw(x):
        img = ground.copy()
        cv2.rectangle(img, (x, 100), (x + 60, 160), (60, 60, 200), -1)          # 里面一个颜色
        cv2.rectangle(img, (x, 100), (x + 60, 160), (255, 255, 255), 2)
        return img
    before, after = draw(40), draw(40 + round(PROBE))
    driver = NS(changed_boxes=lambda: [(96.0, 100.0, 16.0, 60.0)],          # 只报了右边缘一条
                capture=lambda: after, next_change=lambda t: True)
    old = look_tools._human_drag
    look_tools._human_drag = lambda d, sleep, x, y, ddx, ddy, **k: (x + ddx, y + ddy)
    try:
        got = LiveRunner(None, sleep=lambda s: None)._probe_mover(
            driver, before, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, 300.0, 0.0, (0, 360, 60, 400))
    finally:
        look_tools._human_drag = old
    _, _, (tx, ty), _box, _, free = got
    assert abs(tx - PROBE) <= 1 and abs(ty) <= 1 and free == (True, False)


def test_drag_watches_the_thing_while_dragging_and_corrects_until_it_lines_up():
    """边拖边看：它只跟手动一半、只能横着走，模型框的目标还在别的高度：按住看清它怎么跟手，拖过去，截图补到对准再松手。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    from cyber_worker.flow.live import LiveRunner, Run
    rng = np.random.default_rng(1)
    ground = cv2.GaussianBlur(rng.integers(0, 255, (400, 600, 3), dtype=np.uint8), (0, 0), 6)

    def draw(piece_x):
        img = ground.copy()
        cv2.rectangle(img, (400, 100), (450, 150), (30, 30, 30), 2)               # 缺口
        cv2.circle(img, (450, 125), 8, (30, 30, 30), 2)
        cv2.rectangle(img, (round(piece_x), 100), (round(piece_x) + 50, 150), (240, 120, 40), -1)
        cv2.rectangle(img, (round(piece_x), 100), (round(piece_x) + 50, 150), (30, 30, 30), 2)
        cv2.circle(img, (round(piece_x) + 50, 125), 8, (30, 30, 30), 2)
        return img
    state, events = {"x": 40.0}, []

    def mouse(kind, x, y):
        events.append((kind, x, y))
        if kind == "drag":
            state["x"] = 40 + 0.5 * (x - events[0][1])                             # 手挪 2 点它挪 1 点，只横着
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0),
                capture=lambda: draw(state["x"]), elements=lambda: [("e1", "验证")], mouse_event=mouse,
                rect=lambda ref: None, next_change=lambda t: True, changed_at=lambda rect: True,
                changed_boxes=lambda: [(40.0, 100.0, 70.0, 50.0)])
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate_many = lambda png, names: [(30 / 600, 340 / 400, 90 / 600, 380 / 400), (390 / 600, 60 / 400, 470 / 600, 130 / 400),
                                        (28 / 600, 88 / 400, 110 / 600, 162 / 400)]    # 缺口框得偏上了一截
    r._drag_look(Run("r1", "滑块"), NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                       think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
    assert events[-1][0] == "up" and abs(state["x"] - 400) <= 2                     # 拼图块到了缺口


def test_pressing_pushes_back_once_when_the_way_to_the_target_is_blocked():
    """朝目标那边推不动（顶到头了）：先别松手，反过来推一下，动了就照它实际怎么动的来。"""
    from types import SimpleNamespace as NS

    import numpy as np

    import cyber_worker.flow.agent.tools.look as look_tools
    from cyber_worker.flow.live import PROBE, LiveRunner
    frame = np.zeros((400, 600, 3), np.uint8)
    pushes, ups = [], []
    driver = NS(changed_boxes=lambda: [(10.0, 100.0, 120.0, 60.0)] if len(pushes) > 1 else [],   # 第二下（反推）才动
                capture=lambda: frame, next_change=lambda t: True, mouse_event=lambda kind, x, y: ups.append(kind))
    r = LiveRunner(None, sleep=lambda s: None)
    r._moved_block = lambda *a: ((PROBE, 0.0), (10, 100, 70, 160))
    old = look_tools._human_drag
    look_tools._human_drag = lambda d, sleep, x, y, ddx, ddy, **k: pushes.append((round(ddx), round(ddy))) or (x + ddx, y + ddy)
    try:
        got = r._probe_mover(driver, frame, NS(x=0.0, y=0.0, scale=1.0), 30.0, 380.0, -300.0, 0.0, (0, 360, 60, 400))
    finally:
        look_tools._human_drag = old
    assert pushes == [(-round(PROBE), 0), (2 * round(PROBE), 0)] and "up" not in ups   # 往左推不动，往回推，没松手
    (wx, wy), _, (tx, _ty), _box, _, free = got
    assert (round(wx), round(wy)) == (round(PROBE), 0) and tx == PROBE and free == (True, False)


def test_when_only_the_handle_itself_moves_its_own_motion_tells_which_way_it_can_go():
    """被把手带着动的东西没认出来：看把手自己怎么动。手斜着推、它只横着走，就知道只能水平拖。"""
    from types import SimpleNamespace as NS

    import cv2
    import numpy as np

    import cyber_worker.flow.agent.tools.look as look_tools
    from cyber_worker.flow.live import LiveRunner
    rng = np.random.default_rng(2)
    ground = cv2.GaussianBlur(rng.integers(0, 255, (400, 600, 3), dtype=np.uint8), (0, 0), 6)

    def draw(x):
        img = ground.copy()
        cv2.rectangle(img, (round(x), 340), (round(x) + 60, 380), (220, 110, 30), -1)    # 把手
        cv2.rectangle(img, (round(x) + 20, 355), (round(x) + 40, 365), (255, 255, 255), -1)
        return img
    pos = {"x": 30.0}
    before = draw(30)

    def push(d, sleep, x, y, ddx, ddy, **k):
        pos["x"] += ddx                                                          # 只跟着横着走
        return x + ddx, y + ddy
    driver = NS(changed_boxes=lambda: [(30.0, 340.0, 90.0, 40.0)], capture=lambda: draw(pos["x"]),
                next_change=lambda t: True)
    old = look_tools._human_drag
    look_tools._human_drag = push
    try:
        got = LiveRunner(None, sleep=lambda s: None)._probe_mover(
            driver, before, NS(x=0.0, y=0.0, scale=1.0), 60.0, 360.0, 300.0, -200.0, (30, 340, 90, 380))
    finally:
        look_tools._human_drag = old
    (wx, wy), _, (tx, ty), _box, _, free = got
    assert wy < -5 and abs(ty) <= 1 and abs(tx - wx) <= 1 and free == (True, False)   # 手往上推了，它没往上走


def test_looking_in_between_does_not_reset_the_attempt_count():
    """拖了没过 → 放大看一眼 → 再拖没过：看一眼不算进展，「第 N 次尝试」接着往上数；真有进展才回到 1。"""
    from cyber_worker.flow.live import _Stuck
    s = _Stuck(tries=99)
    fail = "按看到的拖「滑块」：拖了 300, 0 点（新出现：验证失败，请重试）"
    s.after("drag_look", "a", "")
    s.after("zoom", "b", fail)                       # 第一回拖失败了
    assert s.attempt == 2
    s.after("drag_look", "a", "放大看「缺口」，看到：在右边")   # 上一步只是看：不清零
    assert s.attempt == 2
    s.after("drag_look", "a", fail)                  # 又失败
    assert s.attempt == 3
    s.after("click", "c", "点击 e1（新出现：验证通过）")     # 有进展
    assert s.attempt == 1                            # 回到 1


def test_repeating_the_same_try_keeps_counting_across_a_look():
    """同样的拖法一回回重来、中间放大看一眼：还是同一个死局，次数接着往上数。"""
    from cyber_worker.flow.live import _Stuck
    s = _Stuck(tries=99)
    for done in ("", "拖了 300, 0 点", "拖了 300, 0 点"):
        s.after("drag_look", "same", done)
    assert s.attempt == 3
    s.after("zoom", "look", "拖了 300, 0 点")
    s.after("drag_look", "same", "放大看「缺口」，看到：在右边")
    assert s.attempt == 4


def test_a_helper_that_did_a_background_job_shows_its_screen_again_once_it_works_on_screen():
    """先下载（后台任务，没有画面）、后来上屏动手（第 3 级打开浏览器）：画面又送给它，直播窗不会一直「正在准备」。"""
    import threading

    from cyber_worker.flow import live as live_mod

    class Display:
        def start(self):
            return (0, 0, 100, 100)

        def frame(self):
            return b"jpeg"

    r = LiveRunner(None)
    run = live_mod.Run("r1", "https://www.example.com/v")
    r._w.shows = False  # 下载时标成没有画面
    stop = threading.Event()
    try:
        r._show(run, {}, stop, Display(), object())
        assert r._w.shows and run.live
    finally:
        stop.set()


def test_a_cut_recording_takes_the_recording_name(tmp_path):
    from cyber_worker.flow.media import library
    video = tmp_path / "打开ht-194807.mp4"
    video.write_bytes(b"")
    assert library.title_of(video) == "打开ht-194807"                                      # 没有录像信息：文件名
    video.with_suffix(".json").write_text('{"title": "把滑块拖到最右边"}', encoding="utf-8")
    assert library.title_of(video) == "把滑块拖到最右边"


def test_the_run_trace_is_saved_beside_the_recording_once_it_is_written(tmp_path, monkeypatch):
    from cyber_worker.flow import live as live_mod
    monkeypatch.setattr(sys.modules[live_mod.CaptureMixin.__module__], "TAIL_MAX", 0.0)
    video = tmp_path / "查宿舍-231030.mp4"

    class Capture:
        def __init__(self):
            self.saved = []

        def close(self, **kw):
            self.saved.append(video)

    r = LiveRunner(None)
    r._tail(Capture(), None, "查不到", None, "", ({"text": "多查一下", "steps": []}, [[{"reply": "x"}]]))
    assert json.loads(video.with_suffix(".trace.json").read_text())["text"] == "多查一下"
    assert video.with_suffix(".prompts.json.gz").exists()


def test_a_new_way_after_no_effect_is_the_next_attempt_and_progress_resets_it():
    """闯关第 4、5 关那样：拖了没跟着动 → 换个说法再拖 = 第 2 次；进下一关一次点三个没点上 → 原样再点不算 →
    改成一个一个点 = 第 2 次；点上了就回到 1。只看的步骤不打断。"""
    a, done = live_module._Attempts(), []

    def step(tool, args, result=None, renamed=False):
        n = a.step(tool, args, done, renamed)
        if result is not None:
            done.append(result)
        return n

    assert step("drag_look", {"target": "滑块"}, "按住拖了，但「拼图块」没跟着动") == 1
    assert step("drag_look", {"target": "滑轨上的滑块按钮", "goal": "过第 4 关"}, "拖了 275, 0 点") == 2
    assert step("read", {}, "读到：第 5 / 5 关") == 2
    assert step("click_look", {"target": "门 山 风"}, "点了 3 处，其中 3 处点了那一块没有变化（可能没点上）") == 1
    done.append("提醒：这样一直没有进展")
    assert step("zoom", {"q": "格子里有哪些字"}, "看到：门、山、风") == 1
    assert step("click_look", {"target": "门 山 风"}, "点了 3 处，其中 3 处点了那一块没有变化（可能没点上）") == 1
    assert step("click_look", {"target": "写着「门」字的格子"}, "点过的 1 处整块换成了新的内容（新出现：1）") == 2
    assert step("click_look", {"target": "写着「山」字的格子"}, "（新出现：2）") == 1
    assert step("click_look", {"target": "写着「风」字的格子"}, "点了那一块没有变化") == 1
    assert step("click_look", {"target": "写着「风」字的格子"}, "", renamed=True) == 2  # 做法一样、模型说换了办法


def test_a_piece_back_where_it_started_after_the_drag_bounced():
    """松手停稳后，要挪的那块原来的地方又和拖之前一样：弹回原处了；它留在了新位置、页面换了题都不算。"""
    before = np.zeros((100, 200, 3), np.uint8)
    before[40:60, 10:30] = 255  # 拼图块在左边
    moved = before.copy()
    moved[40:60, 10:30] = 0
    moved[40:60, 150:170] = 255  # 留在了缺口里
    box = (10, 40, 30, 60)
    assert live_module._bounced(before, before.copy(), box)
    assert not live_module._bounced(before, moved, box)
    assert not live_module._bounced(before, None, box)
    goal = (150, 40, 170, 60)
    assert live_module._bounced(before, before.copy(), box, goal)  # 缺口还是老样子：弹回了
    copied = before.copy()
    copied[40:60, 150:170] = 255  # 拖的是拷贝：原处还在，目标那里多了一份
    assert not live_module._bounced(before, copied, box, goal)
    assert live_module._NO_EFFECT.search("拖了 200, 0 点；松手后它又弹回了原处，没成")


def test_drag_look_says_so_when_the_piece_snaps_back_after_letting_go():
    """拖过去松手后：拼图块留在缺口里照常报；又回到原处（页面判没对准）就写弹回原处、这一步算没做成。"""
    from types import SimpleNamespace as NS

    import cv2

    from cyber_worker.flow.live import LiveRunner, Run

    def board(piece_at: int):
        img = np.full((400, 600, 3), 200, np.uint8)
        for x0 in (piece_at, 400):
            cv2.rectangle(img, (x0, 100), (x0 + 50, 150), (30, 30, 30), 2)
            cv2.circle(img, (x0 + 50, 125), 8, (30, 30, 30), 2)
        return img

    def drag(stays: bool, says: str = ""):
        state = {"img": board(40), "say": ""}

        def mouse(kind, x, y):
            if kind == "up" and stays:
                state["img"] = board(400)
            if kind == "up":
                state["say"] = says  # 页面在松手那一下就写出结果

        driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=600.0, height=400.0, scale=1.0), capture=lambda: state["img"],
                    elements=lambda: [("e1", "验证"), ("e2", state["say"])], mouse_event=mouse, rect=lambda ref: None)
        r = LiveRunner(None, sleep=lambda s: None)
        r.locate_many = lambda png, names: [(0.05, 0.8, 0.12, 0.88), (394 / 600, 88 / 400, 470 / 600, 162 / 400),
                                            (28 / 600, 88 / 400, 110 / 600, 162 / 400)]
        run = Run("r1", "滑块")
        said = r._drag_look(run, NS(tool="drag_look", args={"look": "滑块", "to_look": "缺口", "moving": "拼图块"},
                                    think=""), driver, (0.0, 0.0, 1920.0, 1080.0))
        return said, run.steps[-1].failed

    said, failed = drag(stays=True)
    assert "弹回" not in said and not failed
    said, failed = drag(stays=False)
    assert "弹回了原处" in said and failed
    said, _ = drag(stays=True, says="验证失败，请重试")  # 松手那一下冒出来的提示算新出现的，第几次尝试照它数
    assert "验证失败，请重试" in said and live_module._NO_EFFECT.search(said)


def test_a_step_label_is_short_and_never_half_a_sentence():
    """字幕上的步骤名：模型给了短名字就用它；没给就取第一个小句，放不下截断加省略号，结尾不留逗号。"""
    from cyber_worker.engine import planner
    assert planner.step_name({"name": "「验证区域」。"}) == "验证区域" and planner.step_name({}) == ""
    assert planner.step_name({"name": "当前画面上所有图片格子"}) == "当前画面上所有图"
    assert live_module.label_of("请依次点击：猫、帽子，狗在后面") == "请依次点击：猫、帽子"
    assert live_module.label_of("当前画面上所有图片格子里的内容，看看有没有") == "当前画面上所有图片格子里…"
    assert live_module.label_of("好的，") == "好的"
    assert live_module.with_verb("找", "选甜甜圈图") == "选甜甜圈图"
    assert live_module.label_of("代表「地」的图标（可能是土地、山、石头之类的图案）") == "代表「地」的图标"
    assert live_module.label_of("红色的电吉他(左上角") == "红色的电吉他"
    assert live_module.with_verb("放大看", "验证区域") == "放大看验证区域"


def test_a_thing_that_only_moves_away_from_the_goal_is_at_its_end():
    """朝目标推不动、反过来才动：它只能往反方向走；目标在走不到的那一边就是认错了。"""
    side = live_module._blocked_side(-100, 0, 24, 0, (True, False))
    assert side == live_module.SIDES["right"]
    assert live_module._blocked_side(100, 0, 24, 0, (True, False)) is None
    assert live_module._behind((28, 88, 110, 162), (0, 88, 20, 162), side)
    assert not live_module._behind((28, 88, 110, 162), (394, 88, 470, 162), side)


def test_a_result_that_differs_from_what_was_expected_is_a_mismatch():
    """工具报的没起作用、页面冒出来的报错都算和预想不一样；只是新出现了普通的字不算。"""
    for said in ("点击 e3（画面没有变化）", "拖完又弹回原处", "（一闪就没了：「验证失败，请重试」）", "（新出现：密码不正确）",
                 "「滑块」只能往右挪，认出的「缺口」却在另一边"):
        assert live_module._NO_EFFECT.search(said), said
    assert not live_module._NO_EFFECT.search("点击 e3（新出现：验证通过）")


def test_a_clicked_tile_counts_as_swapped_by_its_content_when_the_model_is_there():
    """点过的那一块：有以图搜图的模型就比内容（余弦低于 SWAP_SIM 才算换了新图），没有就比像素。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner
    geo = NS(x=0.0, y=0.0, scale=1.0)
    before = np.full((100, 100, 3), 200, np.uint8)
    ticked = before.copy()
    ticked[40:60, 40:60] = 30  # 打了个勾：像素差不小
    r = LiveRunner(None, sleep=lambda s: None)
    r.see = NS(arrays=lambda ims: np.array([[1.0, 0.0], [0.95, (1 - 0.95 ** 2) ** 0.5]]))  # 内容几乎一样
    assert not r._swapped(before, ticked, geo, (50, 50, 30))
    r.see = NS(arrays=lambda ims: np.array([[1.0, 0.0], [0.2, (1 - 0.04) ** 0.5]]))  # 内容换了
    assert r._swapped(before, ticked, geo, (50, 50, 30))
    r.see = NS(arrays=lambda ims: (_ for _ in ()).throw(RuntimeError("坏了")))  # 模型坏了：退回比像素
    assert r._swapped(before, np.zeros_like(before), geo, (50, 50, 30)) is True
    assert r._swapped(before, before.copy(), geo, (50, 50, 30)) is False


def test_screens_are_joined_by_their_overlap_and_same_words_are_not_merged():
    acc: list[str] = []
    assert live_module.merge_screen(acc, ["妈妈 好的", "爸爸 收到", "妈妈 好的"])
    assert live_module.merge_screen(acc, ["爸爸 收到", "妈妈 好的", "我 好的", "妈妈 好的"])
    assert acc == ["妈妈 好的", "爸爸 收到", "妈妈 好的", "我 好的", "妈妈 好的"]
    assert not live_module.merge_screen(acc, ["姐姐 晚饭吃饺子"])  # 和上一屏没有重合：中间可能漏了


def test_the_range_between_two_markers_and_which_way_time_runs():
    page = ["没有更早的消息了", "前天", "a", "昨天", "b", "b", "c", "今天", "d"]
    lines = live_module.content_lines(page)
    part, a, b = live_module.between(lines, live_module.marker("昨天"), live_module.marker("今天"))
    assert part == ["b", "b", "c"] and a and b
    assert live_module.between(lines[::-1], live_module.marker("昨天"), live_module.marker("今天"))[0] == ["c", "b", "b"]
    assert live_module.between(lines, None, live_module.marker("前天"))[0] == []
    assert live_module.time_order(["前天", "x 09:10", "昨天", "y 08:00", "今天"]) == 1
    assert live_module.time_order(["今天 12:00", "昨天 18:00", "前天 08:00"]) == -1
    assert live_module.time_order(["妈妈 08:01", "爸爸 09:30", "我 11:02"]) == 1 and live_module.time_order(["没有时间"]) == 0
    assert live_module.marker("第(1|2)集").search("第2集") and live_module.marker("a+(").search("a+(")


class _Chat:
    """假的聊天窗口：新的在下面，一开始在最下面；翻到最上面先显示「正在加载…」，下一次读画面时才加载出更早的一批。"""

    def __init__(self, lines, batch=12, view=8):
        self.all, self.batch, self.view = lines, batch, view
        self.shown = max(0, len(lines) - batch)
        self.top = len(lines) - self.shown - view  # 在已加载的里面，画面从第几条开始
        self.loading = False

    def _loaded(self):
        return self.all[self.shown:]

    def elements(self):
        if self.loading:  # 读一次画面的工夫，更早的那批就加载好了（画面停在原来那条上）
            more = min(self.batch, self.shown)
            self.shown -= more
            self.top += more
            self.loading = False
            return [("e0", "正在加载…")] + [(f"m{i}", t) for i, t in enumerate(self._loaded()[self.top:self.top + self.view])]
        head = [("e0", "没有更早的消息了" if self.shown == 0 else "上滑加载更早的消息")] if self.top == 0 else []
        return head + [(f"m{self.shown + self.top + i}", t) for i, t in enumerate(self._loaded()[self.top:self.top + self.view])]

    def scroll(self, direction, amount, ref=None):
        n = len(self._loaded())
        self.top = max(0, self.top - amount) if direction == "up" else min(max(0, n - self.view), self.top + amount)
        if self.top == 0 and self.shown > 0:
            self.loading = True

    def groups(self):
        return {}


def _chat_lines():
    return (["前天"] + [f"妈妈 08:{i:02d} 好的" for i in range(10)] + ["昨天"] + [f"爸爸 09:{i:02d} 收到" for i in range(13)]
            + ["我 23:00 好的", "今天"] + [f"姐姐 10:{i:02d} 吃饭" for i in range(9)])


def test_read_all_reads_yesterday_by_going_up_to_its_start_and_down_to_today():
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner, Run
    r = LiveRunner(None, sleep=lambda s: None)
    viewed: dict = {}
    said = r._read_all(Run("r1", "读昨天"), NS(args={"from": "昨天", "to": "今天"}, think=""), _Chat(_chat_lines()), viewed)
    assert "读了 14 条" in said and "读全了" in said, said
    assert "「爸爸 09:00 收到」" in said and "「我 23:00 好的」" in said
    said = r._read_all(Run("r2", "读前天"), NS(args={"from": "前天", "to": "昨天"}, think=""), _Chat(_chat_lines()), viewed)
    assert "读了 10 条" in said and "读全了" in said, said
    said = r._read_all(Run("r3", "读到前天为止"), NS(args={"to": "昨天"}, think=""), _Chat(_chat_lines()), viewed)
    assert "读了 11 条" in said and "读全了" in said, said  # 从最开头（「前天」那行也算一条）读到「昨天」之前
    said = r._read_all(Run("r4", "读后天"), NS(args={"from": "后天"}, think=""), _Chat(_chat_lines()), viewed)
    assert "没有读" in said


def test_messages_belong_to_the_nearest_time_label_above_them():
    """QQ、微信：隔一阵才有一个时间标签，今天的只写钟点。昨天 = 第一个「昨天」标签之后、第一个只有钟点的标签之前；
    中间的「昨天 23:10」标签不算一条消息。结尾标记只在开头之后找。"""
    lines = ["08:02", "早上的旧消息", "昨天 21:30", "妈妈 吃了吗", "爸爸 吃了", "昨天 23:10", "我 晚安", "08:15", "姐姐 早"]
    part, a, b = live_module.between(lines, live_module.marker("^昨天"), live_module.marker(r"^\d{1,2}:\d{2}$"))
    assert part == ["妈妈 吃了吗", "爸爸 吃了", "我 晚安"] and a and b


def test_a_half_shown_item_at_the_edge_is_replaced_by_the_full_one():
    """两屏边上那条只露一半（读出来只有头像那一格）：按中间重合的那串接上，露一半的换成完整的，不算两条。"""
    acc = ["妈 | 妈妈07:40 | 奶奶说想你们了", "爸 | 爸爸08:02 | 收到", "小 | 小舅08:10 | 好的", "姐"]
    assert live_module.merge_screen(acc, ["妈妈07:40 | 奶奶说想你们了", "爸 | 爸爸08:02 | 收到", "小 | 小舅08:10 | 好的",
                                          "姐 | 姐姐08:30 | 好的", "我 | 我09:00 | 好的"])
    assert acc == ["妈 | 妈妈07:40 | 奶奶说想你们了", "爸 | 爸爸08:02 | 收到", "小 | 小舅08:10 | 好的", "姐 | 姐姐08:30 | 好的",
                   "我 | 我09:00 | 好的"]


def test_a_grid_question_is_judged_cell_by_cell_and_swapped_cells_are_checked_again():
    """一格一格的选图题：按格子判断（模型看标了编号的图，回含有它哪怕一部分的格子），点下去；点过换了新图的
    那格程序自己再看，新图里还有就接着点，没有了就明说这一题选完了、直接提交。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner, Run
    rng = np.random.default_rng(5)
    screen = np.full((600, 800, 3), 255, np.uint8)
    boxes = [(100 + c * 130, 100 + r * 130) for r in range(3) for c in range(3)]
    for x, y in boxes:
        screen[y:y + 124, x:x + 124] = rng.integers(30, 220, (124, 124, 3), dtype=np.uint8)
    state = {"img": screen.copy()}

    def click(x, y):
        clicks.append((round(x), round(y)))
        if len(clicks) == 1:  # 第一下点的那格（第 2 格）换成了新图
            bx, by = boxes[1]
            state["img"] = state["img"].copy()
            state["img"][by:by + 124, bx:bx + 124] = rng.integers(30, 220, (124, 124, 3), dtype=np.uint8)

    clicks, asked = [], []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0),
                capture=lambda: state["img"], elements=lambda: [("e1", "验证")], click_at=click, rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (100 / 800, 100 / 600, 490 / 800, 490 / 600)
    r.locate_all = lambda *a: [(0.0, 0.0, 1.0, 1.0)]  # 按格子判断时不该用到它
    answers = iter([[2, 5], [2]])  # 先选第 2、5 格；第 2 格换的新图里还有
    r.pick_cells = lambda png, what, n, only=(), skip=(): (asked.append((n, list(only))), next(answers))[1]
    r.see = NS(arrays=lambda ims: np.eye(2) if not np.array_equal(ims[0], ims[1]) else np.ones((2, 2)) / 2 ** 0.5)
    said = r._click_look(Run("r1", "选出汽车"), NS(tool="click_look", args={"look": "有汽车的格子", "all": True}, think=""),
                         driver, (0.0, 0.0, 1920.0, 1080.0))
    assert asked == [(9, []), (9, [2])]  # 先看全部 9 格；再只看真换了新图的第 2 格（第 5 格画面没变，不回头看）
    assert clicks[0] == (100 + 130 + 62, 100 + 62) and len(clicks) == 3  # 第 2 格、第 5 格、换了新图的第 2 格
    assert "按格子判断" in said and "这一题选完了" in said and "直接提交" in said, said


def test_an_alarming_status_that_never_changes_while_the_screen_does_is_marked_as_possibly_stale():
    """「验证码已经过期」写在控件说明里好几步都没变，画面别处一直在变：标出来可能是旧的；画面没变过就不标。"""
    stale = live_module._StaleNotes()
    expired = ("e1", "验证码已经过期，请重新选中该复选框")
    assert "可能是旧的" not in stale.mark((expired, ("e2", "选出汽车")))[0][1]
    assert "可能是旧的" not in stale.mark((expired, ("e2", "选出公交车")))[0][1]
    assert "可能是旧的" in stale.mark((expired, ("e2", "选出摩托车")))[0][1]
    calm = live_module._StaleNotes()
    for _ in range(4):
        got = calm.mark((("e1", "密码错误"), ("e2", "登录")))
    assert "可能是旧的" not in got[0][1]  # 画面一直没变：那就是现在的状态


def test_a_cell_that_only_animated_when_selected_is_not_taken_for_a_new_picture():
    """点了以后格子在缩小、打勾的动画里，刚点完截的那张看着像换了：停稳以后和点之前一样（同一张图）就不算换新图，
    不再回头看、不再点（再点会取消选中）。"""
    from types import SimpleNamespace as NS

    from cyber_worker.flow.live import LiveRunner, Run
    rng = np.random.default_rng(6)
    screen = np.full((600, 800, 3), 255, np.uint8)
    for r in range(3):
        for c in range(3):
            screen[100 + r * 130:224 + r * 130, 100 + c * 130:224 + c * 130] = rng.integers(30, 220, (124, 124, 3), np.uint8)
    moving = screen.copy()
    moving[100:224, 230:354] = 255  # 动画中：那一格一片白
    shots = {"n": 0}

    def capture():
        shots["n"] += 1
        return moving if shots["n"] == 2 else screen  # 点完紧接着那一张在动画里，后面都停稳了

    clicks, asked = [], []
    driver = NS(geometry=lambda: NS(x=0.0, y=0.0, width=800.0, height=600.0, scale=1.0), capture=capture,
                elements=lambda: [("e1", "验证")], click_at=lambda x, y: clicks.append((x, y)), rect=lambda ref: None)
    r = LiveRunner(None, sleep=lambda s: None)
    r.locate = lambda png, ask: (100 / 800, 100 / 600, 490 / 800, 490 / 600)
    r.locate_all = lambda *a: []  # 按格子判断时不该用到它
    r.pick_cells = lambda png, what, n, only=(), skip=(): (asked.append(list(only)), [2])[1]
    r.see = NS(arrays=lambda ims: np.eye(2) if not np.array_equal(ims[0], ims[1]) else np.ones((2, 2)) / 2 ** 0.5)
    said = r._click_look(Run("r1", "选自行车"), NS(tool="click_look", args={"look": "自行车", "all": True}, think=""),
                         driver, (0.0, 0.0, 1920.0, 1080.0))
    assert len(clicks) == 1 and asked == [[]], (clicks, asked)
    assert "这一题选完了" in said and "又看了" not in said, said


def test_a_selected_cell_is_the_same_picture_shrunk_not_a_new_one():
    """选中的格子：同一张图缩小一圈、加了白边和蓝色的勾，算同一张图；真换了新图才不是。"""
    import cv2
    rng = np.random.default_rng(7)
    before = cv2.GaussianBlur(rng.integers(0, 255, (120, 120, 3), np.uint8), (5, 5), 0)
    selected = np.full_like(before, 255)
    small = cv2.resize(before, (96, 96), interpolation=cv2.INTER_AREA)
    selected[12:108, 12:108] = small
    cv2.circle(selected, (16, 16), 12, (232, 115, 26), -1)
    other = cv2.GaussianBlur(rng.integers(0, 255, (120, 120, 3), np.uint8), (5, 5), 0)
    from cyber_worker.flow.verify import SAME_PICTURE, shrunk_match
    assert shrunk_match(before, selected) >= SAME_PICTURE
    assert shrunk_match(before, before.copy()) >= SAME_PICTURE
    assert shrunk_match(before, other) < SAME_PICTURE


def test_a_task_that_needed_looking_at_the_picture_is_not_saved_as_a_flow():
    lib = FakeLibrary()
    r, _, _, _ = agent_runner([D("create_flow", name="验证", inputs={}), D("open", target="y"), D("click", target="e1"),
                                   D("click_look", look="有汽车的格子"), D("save_flow"), D("finish", result="过了")],
                                  None, lib)
    r._click_look = lambda run, d, driver, screen, areas=None: "点了「有汽车的格子」"
    r.start("把验证做完")
    st = wait_end(r)
    assert lib.saved is None  # 每次的图都不一样：存下来回放不了
    assert "这次有回放不了的动作（当场看画面、描线），不存流程" in names(st)


def test_claiming_done_when_every_hands_on_step_failed_is_sent_back_once():
    lib, driver = FakeLibrary(), FakeDriver()
    lib.ops, lib.back = ("验证",), {"验证": ("x/flows/验证.yaml", "记事本")}
    lib.replay = lambda flow_id, variables, io, gate: ("failed", "s01 没找到要点的目标")
    r, _, _, asked = agent_runner([D("reuse_flow", flow="验证", inputs={}), D("finish", result="通过了"),
                                   D("fail", reason="没做成")], driver, lib)
    r.start("把验证做完")
    st = wait_end(r)
    assert any("动手的每一步都没成功" in x for x in asked[-1]["done"])  # 画面上的「通过」可能是上次留下的
    assert st["status"] != "done"


class _Canvas(FakeDriver):
    """按住拖就在画布上留下笔迹（ink=False：按住拖什么都不出）。"""

    def __init__(self, ink=True):
        super().__init__()
        self.ink, self.img, self.events, self.pen = ink, np.full((100, 100, 3), 255, np.uint8), [], None

    def frame(self):
        return (2000.0, 100.0, 100.0, 100.0)

    def mouse_event(self, kind, x, y, button="left"):
        import cv2
        self.events.append(kind)
        p = (round(x - 2000), round(y - 100))
        if kind == "drag" and self.pen and self.ink:
            cv2.line(self.img, self.pen, p, (0, 0, 0), 2)
        self.pen = None if kind == "up" else p

    def capture(self):
        return self.img.copy()


def test_stroke_draws_one_continuous_line_and_says_whether_ink_came_out():
    driver = _Canvas()
    r, _, _, asked = agent_runner([D("create_flow", name="画", inputs={}), D("open", target="y"),
                                   D("stroke", shape="ellipse", box=[200, 200, 800, 800]), D("save_flow"),
                                   D("finish", result="画好了")], driver)
    r.start("画个圆")
    st = wait_end(r)
    assert driver.events[0] == "down" and driver.events[-1] == "up" and driver.events.count("down") == 1
    assert driver.events.count("drag") > 50  # 一笔连贯走完，不是几段直线
    said = next(x for x in asked[3]["done"] if x.startswith("画圆"))
    assert "画上了" in said
    assert "这次有回放不了的动作（当场看画面、描线），不存流程" in names(st)
    step = next(s for s in st["steps"] if s["name"] == "画圆")
    assert step["glide"] and step["drag"]  # 直播窗的光标沿同一条路走


def test_stroke_that_leaves_no_ink_says_so():
    driver = _Canvas(ink=False)
    r, _, _, asked = agent_runner([D("create_flow", name="画", inputs={}), D("open", target="y"),
                                   D("stroke", shape="line", points=[[100, 500], [900, 500]]),
                                   D("fail", reason="画不上")], driver)
    r.start("画条线")
    wait_end(r)
    assert any("没画上" in x for x in asked[3]["done"])
