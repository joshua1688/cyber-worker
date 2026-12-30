"""监控：新旧对齐、什么时候去读、读取记录、监控设置和信号。"""

from datetime import datetime, timedelta

import numpy as np
import pytest
from fakes import FakeIO
from helpers import screen_with

from cyber_worker.adapters.monitors import ScreenWatch, all_specs, parse_key, workflow_specs
from cyber_worker.automation.runner import ReadResult, RunResult, RunStatus
from cyber_worker.automation.schema import AutoRun, Click, Read, Region, Wait, Window, Workflow
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.automation.vision.read import Block
from cyber_worker.engine.monitor import FAIL_GAP, MIN_GAP, MonitorLoop, align
from cyber_worker.engine.ports.monitor import MonitorRun, MonitorSpec, Piece, Reading
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.monitor_store import SqliteMonitorStore

AT = "2026-10-30T10:00:00"


def reading(*texts):
    return Reading(True, run_id="r", pieces=[Piece("image", "[图片]") if t == "[图片]" else Piece("text", t) for t in texts])


def texts(run):
    return [p.text for p in run.new]


# ---- 哪些是新的：和记住的按画面顺序比，没见过的就是新的；不管新的出现在上面还是下面 ----

def test_first_read_only_remembers():
    run = align(None, reading("a", "b", "c"), AT)
    assert run.first and run.new == [] and run.tail == ["a", "b", "c"]


def test_nothing_remembered_is_like_the_first_read():
    run = align([], reading("a", "b"), AT)
    assert run.first and run.new == []


def test_new_at_the_bottom():
    """聊天：新消息在最底下。"""
    run = align(["小王：明早7点", "[图片]", "收到"], reading("小王：明早7点", "[图片]", "收到", "阿紫加入", "路线有吗"), AT)
    assert texts(run) == ["阿紫加入", "路线有吗"] and not run.gap


def test_new_at_the_top():
    """动态、按最新排的评论：新的在最上面。不用告诉它，照样认得出。"""
    run = align(["c", "b", "a"], reading("e", "d", "c", "b", "a"), AT)
    assert texts(run) == ["e", "d"]


def test_new_inserted_in_the_middle():
    """按热度排的评论：新的插在中间；够长的老评论换了位置、认错一两个字，都不算新的。"""
    first = align(None, reading("老评论一号很长很长", "老评论二号很长很长", "老评论三号很长很长"), "t1")
    run = align(first.tail, reading("老评论二号很长很长", "新来的一条", "老评论一号很长很木"), "t2")
    assert texts(run) == ["新来的一条"] and not run.gap
    assert "老评论三号很长很长" in run.tail  # 看不见了也记着


def test_repeated_messages_are_told_apart():
    """群里一堆「好的」：按顺序比，上次是「问 好的 好的」，这次多出来的两个「好的」才是新的。"""
    run = align(["几点到", "好的", "好的"], reading("几点到", "好的", "好的", "好的", "好的"), AT)
    assert texts(run) == ["好的", "好的"]


def test_said_before_and_said_again_is_new():
    """以前有人说过「张三：好的」，今天他又说了一次：接在后面的那条是新的，不会因为「见过」就漏掉。"""
    memory = ["张三：好的", "李四：明天见", "王五：几点"]
    run = align(memory, reading("李四：明天见", "王五：几点", "张三：好的"), AT)
    assert texts(run) == ["张三：好的"]


def test_scrolled_back_old_messages_are_not_new():
    """往回翻：更早的消息重新露出来，还在记忆里，不算新的。"""
    memory = ["a：一", "b：二", "c：三", "d：四", "e：五"]
    run = align(["c：三", "d：四", "e：五"], reading("c：三", "d：四", "e：五", "f：六"), AT)
    run = align([*memory, "f：六"], reading("a：一", "b：二", "c：三"), AT)
    assert run.new == [] and not run.gap


def test_ocr_noise_doesnt_break_alignment():
    """真窗口里认字不稳：中间多出一段「q」、漏掉一段，只有真的新冒出来的和那段杂字算新的。"""
    tail = ["群消息", "哈哈", "明天", "现在走", "标题", "管理员", "远", "收到", "a", "b"]
    run = align(tail, reading("群消息", "哈哈", "明天", "现在走", "标题", "管理员", "收到", "a", "b", "新来的"), AT)
    assert texts(run) == ["新来的"] and not run.gap


def test_old_line_misread_is_not_new():
    """上次的一条这次认错了一个字（阿紫 → 可紫）：还是旧的；真新来的、和旧的很像的那条照样算新的。"""
    tail = ["周末徒步群", "小王明早7点集合", "我：收到", "阿紫：大家好，路线有吗"]
    run = align(tail, reading("周末徒步群", "小王明早7点集合", "我：收到", "可紫：大家好，路线有吗", "小王：在群文件里",
                              "阿紫：大家好，路线有吗？"), AT)
    assert texts(run) == ["小王：在群文件里", "阿紫：大家好，路线有吗？"]


def test_scrolled_out_old_content():
    """上次的开头已经滚出去了，只剩后半截。"""
    run = align(["a", "b", "c", "d"], reading("c", "d", "e"), AT)
    assert texts(run) == ["e"]


def test_nothing_matches_means_a_gap():
    run = align(["x", "y", "z"], reading("a", "b"), AT)
    assert texts(run) == ["a", "b"] and run.gap


def test_nothing_read_keeps_the_memory():
    run = align(["a", "b"], reading(), AT)
    assert run.new == [] and run.tail == ["a", "b"]


def test_spaces_and_case_dont_matter():
    run = align(["明早7点集合", "ok"], reading("明早 7 点集合", "OK", "新的"), AT)
    assert texts(run) == ["新的"]


def test_memory_keeps_what_is_around_the_screen():
    """记住的最多 SEEN 条：太多了丢掉离现在画面最远的。"""
    from cyber_worker.engine.monitor import SEEN

    run = align([f"旧{i}" for i in range(SEEN)], reading("旧299", "新1", "新2"), AT)
    assert len(run.tail) == SEEN and run.tail[-2:] == ["新1", "新2"] and "旧299" in run.tail


def test_every_seconds_reads_without_waiting_for_a_signal():
    store = SqliteMonitorStore(connect(":memory:"))
    loop = MonitorLoop(None, store)
    m = MonitorSpec("qq/live", "qq", "弹幕", "read", {}, False, 120, False, every_seconds=10)
    now = datetime(2026, 10, 30, 9, 0, 0)
    store.add("qq/live", MonitorRun(now.isoformat(), True, tail=["a"]))
    assert not loop.due(m, now + timedelta(seconds=9)) and loop.due(m, now + timedelta(seconds=10))




























def spec(key="qq/hiking", signal=True, every=120, paused=False):
    return MonitorSpec(key, "qq", "徒步群", "读群消息", {"群名": "徒步群"}, signal, every, paused)


class Clock:
    def __init__(self):
        self.t = datetime(2026, 10, 30, 10, 0)

    def __call__(self):
        return self.t


# ---- 什么时候读 ----

class MemStore:
    def __init__(self):
        self.runs, self.tails = {}, {}

    def last(self, key):
        return (self.runs.get(key) or [None])[-1]

    def tail(self, key):
        return self.tails.get(key)

    def add(self, key, run):
        self.runs.setdefault(key, []).append(run)
        if run.ok:
            self.tails[key] = run.tail

    def forget(self, key):
        self.tails.pop(key, None)


class FakeWatch:
    def __init__(self, *specs):
        self.specs = list(specs)
        self.changed = False
        self.readings = []
        self.reads, self.settled, self.idles = [], [], []
        self.idle, self.wait_left = 0.0, 0.0  # 还要等你停手几秒：后台看的 / 你点的那次在执行器里等的

    def monitors(self):
        return self.specs

    def signal_changed(self, m):
        return self.changed

    def blocked(self, m):
        return getattr(self, "why", "")

    def idle_wait(self, m):
        return self.idle

    def read(self, m, idle=None, on_wait=None):
        self.reads.append(m.key)
        self.idles.append(idle)
        if on_wait:
            on_wait(self.wait_left)  # 还在等你停手：可能被取消
            on_wait(0)
        return self.readings.pop(0)

    def settle(self, m):
        self.settled.append(m.key)


def loop_with(*specs):
    watch, store, clock = FakeWatch(*specs), MemStore(), Clock()
    seen = []
    loop = MonitorLoop(watch, store, now=clock, on_run=lambda k, r: seen.append((k, r)))
    return loop, watch, store, clock, seen


def test_a_blocked_monitor_waits_with_the_reason_and_records_no_failure():
    m = spec()
    loop, watch, store, _, seen = loop_with(m)
    watch.why = "手机锁着屏，解开以后接着看"
    assert loop.tick() == [] and seen == [] and store.last(m.key) is None
    assert loop.states[m.key]["blocked"] == watch.why
    watch.why, watch.readings = "", [reading("a")]
    assert len(loop.tick()) == 1 and m.key not in loop.states


def test_reading_afresh_does_not_wait_for_a_change():
    m = spec()
    loop, watch, _, _, _ = loop_with(m)
    watch.readings = [reading("a"), reading("a")]
    loop.tick()
    assert loop.tick() == []
    loop.read_afresh(m.key)
    watch.why = "锁着屏"
    assert loop.tick() == []   # 读不了：记着，能读了再读
    watch.why = ""
    assert loop.tick()[0][1].first and loop.tick() == []


def test_signal_monitor_reads_when_the_signal_changes():
    loop, watch, store, clock, seen = loop_with(spec())
    watch.readings = [reading("a", "b"), reading("a", "b", "c")]
    loop.tick()  # 第一次：直接读，只记下
    assert watch.reads == ["qq/hiking"] and store.last("qq/hiking").first and watch.settled == ["qq/hiking"]
    clock.t += MIN_GAP * 3
    assert loop.tick() == [] and len(watch.reads) == 1  # 信号没变：不读
    watch.changed = True
    clock.t += timedelta(seconds=10)
    loop.tick()
    assert len(watch.reads) == 2 and texts(store.last("qq/hiking")) == ["c"]
    assert seen[-1][0] == "qq/hiking" and texts(seen[-1][1]) == ["c"]


def test_signal_waits_min_gap():
    loop, watch, _, clock, _ = loop_with(spec())
    watch.readings = [reading("a"), reading("a")]
    loop.tick()
    watch.changed = True
    clock.t += MIN_GAP / 2
    assert loop.tick() == []


def test_timed_monitor():
    loop, watch, _, clock, _ = loop_with(spec(signal=False, every=30))
    watch.readings = [reading("a"), reading("a", "b")]
    loop.tick()
    clock.t += timedelta(minutes=29)
    assert loop.tick() == []
    clock.t += timedelta(minutes=2)
    assert texts(loop.tick()[0][1]) == ["b"]


def test_failed_read_waits_longer_and_keeps_the_tail():
    loop, watch, store, clock, _ = loop_with(spec(signal=False, every=5))
    watch.readings = [reading("a"), Reading(False, "找不到「徒步群」：可能改了名"), reading("a", "b")]
    loop.tick()
    clock.t += timedelta(minutes=6)
    run = loop.tick()[0][1]
    assert not run.ok and run.reason.startswith("找不到") and watch.settled == ["qq/hiking"]  # 没读成：信号不更新
    assert store.tail("qq/hiking") == ["a"]  # 读到哪了不变，下次接着对齐
    clock.t += timedelta(minutes=6)
    assert loop.tick() == []
    clock.t += FAIL_GAP
    assert texts(loop.tick()[0][1]) == ["b"]


def test_paused():
    loop, watch, *_ = loop_with(spec(paused=True), spec("qq/family"))
    watch.readings = [reading("a")]
    loop.tick()
    assert watch.reads == ["qq/family"]
    loop.paused = True  # 全部暂停
    watch.changed = True
    assert loop.tick() == []


# ---- 读取记录 ----

def test_sqlite_store():
    store = SqliteMonitorStore(connect(":memory:"))
    assert store.last("qq/a") is None and store.tail("qq/a") is None
    store.add("qq/a", MonitorRun(AT, True, first=True, tail=["x", "y"]))
    store.add("qq/a", MonitorRun(AT, True, new=[Piece("text", "阿紫：路线有吗"), Piece("image", "[图片]")],
                                 matched="y", tail=["y", "阿紫：路线有吗", "[图片]"]))
    store.add("qq/a", MonitorRun(AT, False, reason="找不到窗口"))
    last = store.last("qq/a")
    assert not last.ok and last.reason == "找不到窗口"
    assert store.tail("qq/a") == ["y", "阿紫：路线有吗", "[图片]"]  # 失败的那次不改读到哪了
    assert [r.matched for r in store.runs("qq/a")] == ["", "y", ""]
    assert store.runs("qq/a")[1].new[1] == Piece("image", "[图片]")
    store.forget("qq/a")
    assert store.tail("qq/a") is None and store.last("qq/a") is not None
    store.remove("qq/a")
    assert store.last("qq/a") is None


# ---- 监控设置和落地 ----

def make_read_workflow(platforms, stem="read", sends=False, auto=None):
    path = platforms / "qq" / "workflows" / f"{stem}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    steps = [Read(id="s01", x=0, y=40, w=400, h=200)]
    if sends:
        steps.append(Click(id="s02", x=1, y=1, sends=True))
    Workflow(name="读群消息", window=Window(app="QQ", width=400, height=300), variables=["群名"], steps=steps,
         auto=auto).dump(path)


def test_workflows_with_auto_run_are_monitors(tmp_path):
    """开了自动运行、带「监控」步骤、不会发送的工作流才是监控；盯几个群就几个，各有各的编号和变量。"""
    platforms = tmp_path / "platforms"
    make_read_workflow(platforms, auto=AutoRun(when="signal", signal=Region(x=10, y=100, w=40, h=30), var="群名",
                                           targets=["徒步群", "家人群"]))
    make_read_workflow(platforms, stem="off")  # 没开自动运行
    make_read_workflow(platforms, stem="send", sends=True, auto=AutoRun())  # 会发送：不能自动跑
    (platforms / "qq" / "workflows" / "坏的.yaml").write_text("name: [\n", encoding="utf-8")
    specs = all_specs(platforms)
    assert [(m.key, m.inputs, m.signal, m.paused) for m in specs] == [
        ("qq/read#徒步群", {"群名": "徒步群"}, True, False), ("qq/read#家人群", {"群名": "家人群"}, True, False)]
    assert parse_key("qq/read#家人群") == ("qq", "read", "家人群") and parse_key("qq/read") == ("qq", "read", None)


def test_live_only_for_workflows_that_dont_move_the_mouse():
    w = Window(app="QQ", width=400, height=300)
    read = Workflow(name="r", window=w, steps=[Wait(id="d01", seconds=1), Read(id="s01", x=0, y=0, w=9, h=9)],
                auto=AutoRun(when="live", every_seconds=20, on=False))
    [m] = workflow_specs("qq", "r", read)
    assert (m.key, m.every_seconds, m.paused, m.inputs) == ("qq/r", 20, True, {})
    opens = read.model_copy(update={"steps": [Click(id="s01", x=1, y=1), *read.steps]})
    assert workflow_specs("qq", "r", opens)[0].every_seconds is None  # 要先点开的：不能一直跑，按定时


def watch_on(tmp_path, run_result, sends=False, signal=None, screen=None):
    platforms = tmp_path / "platforms"
    make_read_workflow(platforms, auto=AutoRun(when="signal" if signal else "every", signal=signal, var="群名",
                                           targets=["徒步群"]))
    calls = []

    def run(app, workflow, inputs, dry, idle=None, on_wait=None):
        calls.append((app, workflow.name, inputs, dry))
        return run_result

    io = FakeIO(screen or (lambda: screen_with(None)))
    watch = ScreenWatch(platforms, io, run, tmp_path / "signals")
    m = watch.monitors()[0]
    if sends:  # 加好以后又加了一步「发送」：读之前再看一眼，不跑
        make_read_workflow(platforms, sends=True, auto=AutoRun())
    return watch, m, calls


def test_watch_reads_with_the_workflow(tmp_path):
    blocks = [Block("text", "10:32", 0, 0, 1, 1), Block("text", "阿紫：路线有吗", 0, 10, 1, 1),
              Block("image", "[图片]", 0, 20, 1, 1), Block("text", "昨天 21:30", 0, 30, 1, 1)]
    result = RunResult("r9", RunStatus.OK, 1, reads=[ReadResult("s01", blocks)])
    watch, m, calls = watch_on(tmp_path, result)
    assert (m.key, m.workflow, m.signal) == ("qq/read#徒步群", "read", False)
    r = watch.read(m)
    assert calls == [("qq", "读群消息", {"群名": "徒步群"}, False)]
    assert r.ok and r.run_id == "r9" and [p.text for p in r.pieces] == ["阿紫：路线有吗", "[图片]"]  # 时间去掉了


@pytest.mark.parametrize(("case", "expect"), [
    ("sends", "会发送东西，不能自动运行"),
    ("no_read", "里没有「监控」步骤"),
    ("failed", "找不到 QQ"),
])
def test_watch_refuses_or_reports(tmp_path, case, expect):
    result = RunResult("r", RunStatus.FAILED if case == "failed" else RunStatus.OK, 0,
                       "找不到 QQ 的窗口" if case == "failed" else "")
    watch, m, calls = watch_on(tmp_path, result, sends=case == "sends")
    r = watch.read(m)
    assert not r.ok and expect in r.reason
    assert (calls == []) == (case == "sends")  # 会发送的工作流根本不跑


def test_watch_missing_workflow(tmp_path):
    watch, m, _ = watch_on(tmp_path, RunResult("r", RunStatus.OK, 1))
    (tmp_path / "platforms" / "qq" / "workflows" / "read.yaml").unlink()
    assert "已经不在了" in watch.read(m).reason


def test_signal_by_screenshot(tmp_path):
    frames = {"img": screen_with(None)}
    watch, m, _ = watch_on(tmp_path, RunResult("r", RunStatus.OK, 1), signal=Region(x=10, y=10, w=60, h=30),
                           screen=lambda: frames["img"])
    assert m.signal and watch.signal_changed(m)  # 还没记过样子：算变了（第一次去读）
    watch.settle(m)
    assert not watch.signal_changed(m)
    img = frames["img"].copy()
    img[20:30, 50:65] = np.array([60, 60, 220], np.uint8)  # 未读数红点出来了
    frames["img"] = img
    assert watch.signal_changed(m)


def test_waits_for_you_outside_the_queue_and_can_be_cancelled():
    """要动鼠标的：你还在用电脑就这一轮先不读，只记下在等（不进执行器干等，不挡住你点的「执行」）；
    取消这次：FAIL_GAP 以内不再自动读。"""
    watch, store, clock = FakeWatch(spec(signal=False)), SqliteMonitorStore(connect(":memory:")), Clock()
    loop = MonitorLoop(watch, store, now=clock)
    seen = []
    loop.on_state = lambda key, state: seen.append(state)
    watch.idle, watch.readings = 95.2, [reading("a")]
    assert loop.tick() == [] and watch.reads == []
    assert loop.states == {"qq/hiking": {"wait": 96, "mine": False}} and seen == [{"wait": 96, "mine": False}]
    assert loop.cancel("qq/hiking") == "snoozed" and loop.states == {}
    watch.idle = 0
    assert loop.tick() == []  # 取消了：一阵子不自动读
    clock.t += FAIL_GAP
    assert [k for k, _ in loop.tick()] == ["qq/hiking"] and watch.idles == [None]  # 后台的：按设置里的等
    assert loop.states == {} and seen[-1] is None


def test_read_you_asked_for_reports_the_wait_and_can_be_cancelled():
    watch, store = FakeWatch(spec()), SqliteMonitorStore(connect(":memory:"))
    loop = MonitorLoop(watch, store, now=Clock())
    seen = []
    loop.on_state = lambda key, state: seen.append(state)
    watch.wait_left, watch.readings = 1.5, [reading("a")]
    assert loop.read_now(spec(), idle=2) is not None and watch.idles == [2]
    assert seen == [{"queued": True, "mine": True}, {"wait": 2, "mine": True}, {"reading": True}, None]

    watch.readings = [reading("a", "b")]
    loop.on_state = lambda key, state: state and state.get("wait") and loop.cancel(key)
    assert loop.read_now(spec(), idle=2) is None and store.last("qq/hiking").first  # 取消了：没记下这次


def test_no_change_still_looks_once_in_a_while():
    """有变化时：一直没看出变化，到了 every_minutes 也去看一次（保底），界面上不用说。"""
    loop, watch, _, clock, _ = loop_with(spec(every=30))
    watch.readings = [reading("a"), reading("a", "b")]
    loop.tick()
    clock.t += timedelta(minutes=29)
    assert loop.tick() == []
    clock.t += timedelta(minutes=2)
    assert texts(loop.tick()[0][1]) == ["b"]


class RowOcr:
    """列表里「家庭群」在第 row 行；标题那一条是别的群（没开着它）。"""

    def __init__(self):
        self.row = 2

    def read(self, crop):
        if crop.shape[0] <= 64:
            return [TextBox("工作群", 10, 10, 60, 16, 1)]
        return [TextBox("家庭群", 60, 20 + 50 * self.row, 50, 16, 1)]


def test_hint_follows_the_name_up_and_down(tmp_path):
    """群在列表里上下跳：比的是名字那一行的样子，挪了位置不算变；那一行冒出红点才算。"""
    platforms = tmp_path / "platforms"
    path = platforms / "qq" / "workflows" / "read.yaml"
    path.parent.mkdir(parents=True)
    Workflow(name="盯家庭群", window=Window(app="QQ", width=400, height=300),
         steps=[Read(id="s01", x=200, y=100, w=190, h=190, find="家庭群")], auto=AutoRun()).dump(path)
    ocr, frame = RowOcr(), {}

    def draw(row, badge=False):
        img = screen_with(None)
        img[20 + 50 * row - 8:20 + 50 * row + 40, 10:190] = 235  # 这一行（头像、名字、预览）
        img[20 + 50 * row:20 + 50 * row + 16, 60:110] = 40  # 名字的笔画
        if badge:
            img[20 + 50 * row + 2:20 + 50 * row + 14, 160:172] = np.array([60, 60, 230], np.uint8)
        frame["img"] = img

    draw(2)
    watch = ScreenWatch(platforms, FakeIO(lambda: frame["img"]), lambda *a: None, tmp_path / "signals", ocr=ocr)
    [m] = watch.monitors()
    assert m.signal and watch.signal_changed(m)  # 还没记过样子：算变了
    watch.settle(m)
    ocr.row = 0
    draw(0)  # 别的群来消息，它被挤到了第 1 行
    assert not watch.signal_changed(m)
    draw(0, badge=True)  # 它自己冒出了红点
    assert watch.signal_changed(m)


def test_signal_by_subscription_skips_screenshots_until_the_region_changes(tmp_path):
    """按区域订阅：关心的那块没变就不截图比（窗口别处变了也不算）；变了才截图确认，并叫醒监控循环。"""
    from cyber_worker.automation.vision.window_watch import WindowWatch
    frames = {"img": screen_with(None)}
    streams = []

    class Frames:
        def __init__(self, on_frame):
            self.on_frame = on_frame
            streams.append(self)

        def stop(self):
            pass

    ww = WindowWatch(lambda geo, on_frame: Frames(on_frame))
    watch, m, _ = watch_on(tmp_path, RunResult("r", RunStatus.OK, 1), signal=Region(x=10, y=10, w=60, h=30),
                           screen=lambda: frames["img"])
    watch.window_watch, watch.wake = ww, ww.wake
    assert watch.signal_changed(m)  # 还没记过样子：先去读
    watch.settle(m)
    assert not watch.signal_changed(m) and len(streams) == 1  # 开始盯：这一次还是截图比
    feed = lambda img: streams[0].on_frame(img, 0.0)  # noqa: E731
    feed(frames["img"])
    shots = []
    watch.io.capture = lambda geo: shots.append(1) or frames["img"]
    assert not watch.signal_changed(m) and shots == []  # 那块没变：不截图
    far = frames["img"].copy()
    far[150:190, 150:190] = 255  # 窗口别处变了
    feed(far)
    assert not watch.signal_changed(m) and shots == [] and not ww.wake.is_set()
    img = far.copy()
    img[20:30, 50:65] = np.array([60, 60, 220], np.uint8)  # 未读数红点出来了
    frames["img"] = img
    feed(img)
    assert ww.wake.is_set() and watch.signal_changed(m) and shots  # 变了：截图确认
    watch.settle(m)
    assert not watch.signal_changed(m)


def test_a_change_in_a_watched_region_wakes_the_loop_before_the_next_round():
    import threading
    import time as _time
    watch = FakeWatch(spec())
    watch.wake = threading.Event()
    loop = MonitorLoop(watch, SqliteMonitorStore(connect(":memory:")), now=Clock())
    ticks = []
    loop.tick = lambda: ticks.append(1) or []
    loop.start(interval=30)
    try:
        watch.wake.set()
        end = _time.monotonic() + 2
        while not ticks and _time.monotonic() < end:
            _time.sleep(0.01)
        assert ticks  # 没等满 30 秒
    finally:
        loop.stop()
