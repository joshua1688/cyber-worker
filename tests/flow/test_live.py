"""助手的任务：先找能复用的流程，有就换数字回放，没有才新建、边做边录。收尾一定干净。"""

from __future__ import annotations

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


class D:
    def __init__(self, tool, reply="", **args):
        self.tool, self.args, self.think, self.reply = tool, args, "想了一下", reply


def agent_runner(answers, driver=None, library=None):
    driver = driver or FakeDriver()
    display = FakeDisplay()
    asked = []
    queue = list(answers)

    def plan(task, building, variables, done, screen, operations=(), history=(), steers=(), persona="", note="",
             viewed=(), groups=None, fresh=frozenset(), thoughts=(), new_words=(), jobs=(), notices=()):
        asked.append({"building": building, "done": done, "screen": screen, "operations": operations, "history": history,
                      "steers": steers, "persona": persona, "note": note, "thoughts": thoughts, "new_words": new_words,
                      "jobs": jobs, "notices": notices})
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


def test_answer_with_a_number_never_read_goes_back_once():
    r, _, _, asked = agent_runner([D("finish", result="结果是 999"), D("finish", result="我确认不了")])
    r.start("算一下")
    st = wait_end(r)
    assert st["note"] == "我确认不了" and "999" in asked[1]["done"][-1]


def test_number_that_was_read_passes():
    assert unseen_numbers("等于 96，一共 1,200", ["显示：96", "1200 件"]) == []
    assert unseen_numbers("等于 96", ["显示：95"]) == ["96"]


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
    monkeypatch.setattr(live_module, "VIEWED_MAX", 5)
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
    monkeypatch.setattr(live_module, "GAME_CMD", [str(fake)])
    driver = FakeDriver()
    driver.pid = lambda: 4242
    r, _, _, asked = agent_runner([D("create_flow", name="玩", app="贪吃蛇", inputs={}), D("play_game", rounds=2),
                                   D("wait_agent"), D("finish", result="玩了两局")], driver)
    r._game = lambda: {"CW_GAME_DIR": str(tmp_path)}
    r.start("跟我玩一下贪吃蛇")
    wait_end(r)
    assert any(x.startswith("已在后台开始：任务 game1") for x in asked[-1]["done"])   # 后台任务：开了就返回
    assert any("game1" in x and "打完了" in x and "每局得分：7、12" in x for x in asked[-1]["notices"])   # 完成通知


def slow_game(tmp_path, monkeypatch, pause):
    fake = tmp_path / "slow_game.py"  # 假的游戏智能体：每局之间停一会儿，好在玩的时候插话 / 叫停
    fake.write_text("import json, sys, time\n"
                    f"for i, s in ((1, 7), (2, 12)):\n    time.sleep({pause})\n"
                    "    print('@cw ' + json.dumps({'round': i, 'score': s}), flush=True)\n")
    monkeypatch.setattr(live_module, "GAME_CMD", [str(fake)])
    driver = FakeDriver()
    driver.pid = lambda: 4242
    return driver


def test_you_can_talk_while_the_game_plays_and_get_an_answer(tmp_path, monkeypatch):
    driver = slow_game(tmp_path, monkeypatch, 0.6)
    r, _, _, asked = agent_runner([D("create_flow", name="玩", app="贪吃蛇", inputs={}), D("play_game", rounds=2),
                                   D("wait_agent"), D("wait_agent", reply="在玩贪吃蛇，第 1 局"), D("wait_agent"),
                                   D("finish", result="玩完了")], driver)
    r._game = lambda: {"CW_GAME_DIR": str(tmp_path)}
    r.start("跟我玩一下贪吃蛇")
    end = time.time() + 3
    while len(asked) < 3 and time.time() < end:   # 已经在 wait_agent 里等了
        time.sleep(0.01)
    r.say("现在玩什么？")
    end = time.time() + 5
    while r.state()["status"] == "running" and time.time() < end:
        time.sleep(0.01)
    heard = next(a for a in asked if a["new_words"])
    assert heard["new_words"] == ("现在玩什么？",) and heard["jobs"][0].startswith("game1：玩「")   # 玩着就听到了，还知道进度
    assert r.state()["talk"][0]["reply"] == "在玩贪吃蛇，第 1 局"
    assert any("每局得分：7、12" in x for a in asked for x in a["notices"])   # 照样玩完


def test_job_kill_stops_the_game(tmp_path, monkeypatch):
    driver = slow_game(tmp_path, monkeypatch, 30)
    r, _, _, asked = agent_runner([D("create_flow", name="玩", app="贪吃蛇", inputs={}), D("play_game"),
                                   D("job_kill", job="game1"), D("finish", result="停了")], driver)
    r._game = lambda: {"CW_GAME_DIR": str(tmp_path)}
    began = time.time()
    r.start("跟我玩一下贪吃蛇")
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
    assert tasky("打开计算器算一下 1+1") and tasky("帮我记一下明天买牛奶") and not tasky("你是谁")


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
                                              D("finish", result="好"), D("finish", result="还在")])
    r.keep_display = True
    r.start("打开计算器")
    first = wait_end(r)
    assert first["kept"] and not display.stopped and not driver.closed  # 虚拟显示器和程序都留着
    r.start("再看看计算器")
    second = wait_end(r)
    assert second["live"] and second["kept"]  # 一开始就有画面，用的是同一块
    assert any(a["screen"] for a in asked[3:])  # 接着用留着的程序：一上来就看得到画面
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
    r._chat = lambda text, history, persona: chatted.append(text) or "心算的答案"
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
