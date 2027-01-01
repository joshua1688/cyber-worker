"""The assistant loop: steps, display, model asks, cancel and errors."""

from __future__ import annotations

import json
import threading
import time
from typing import ClassVar

import numpy as np
import pytest
from live_fakes import (
    D,
    FakeDisplay,
    FakeDriver,
    FakeLibrary,
    FakeTarget,
    _built,
    _scripted,
    agent_runner,
    names,
    runner,
    wait_end,
)

from cyber_worker.automation.io.base import CalibrationError
from cyber_worker.automation.live import (
    BackgroundIO,
    LiveBusy,
    LiveError,
    LiveRunner,
    parse_sum,
    target_moved,
)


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
    assert "保存工作流" not in names(r.state())  # 后面的还没有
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


def test_typed_char_is_reported_after_it_is_really_typed():
    t, seen = FakeTarget(), []
    io = BackgroundIO(t, lambda x, y: None, lambda: None, lambda ch: seen.append((ch, list(t.pressed))), sleep=lambda s: None)
    io.type_char("1")
    assert seen == [("1", ["字:1"])]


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


@pytest.mark.parametrize("looked, no_change", [(True, False), (False, True)])
def test_a_phone_screen_is_judged_by_its_picture(looked, no_change):
    """投屏的手机：窗口里没有控件可比，按回桌面后画面换了就算按上了（不说「画面没有变化」）；画面一样才说没变。"""
    driver = FakeDriver()
    driver.press_key = lambda key: None
    driver.touch = lambda: True
    driver.looks_changed = lambda: looked
    r, _, _, asked = agent_runner([D("open", target="计算器"), D("press_key", key="home")], driver)
    r.start("做点事")
    wait_end(r)
    assert asked[2]["done"][-1].endswith("（画面没有变化）") is no_change


def test_a_small_mark_on_a_phone_screen_counts_as_a_change():
    """单选的圆点太小，整个画面比不出来：看勾没勾；点的那个变了、旁边的跟着变都说出来，后面带的字认得不一样不算。"""
    from cyber_worker.automation.agent.common import flipped
    before = ["勾选圈（第 1 行，勾上了，这一行写着「公开」）", "勾选圈（第 2 行，没勾，这一行写着「私密」）",
              "完成（灰的，现在按不了）", "静音（没选）"]
    after = ["勾选圈（第 1 行，没勾，这一行写着「公 开」）", "勾选圈（第 2 行，勾上了，这一行写着「私密」）",
             "完成", "静音（没选）"]
    assert flipped(before, after) == ["勾选圈第 1 行 没勾", "勾选圈第 2 行 勾上了", "完成 现在能按了"]
    assert flipped(before, before) == []

    driver = FakeDriver()
    picked = []
    driver.elements = lambda *a: [("e1", f"勾选圈（第 1 行，{'勾上了' if picked else '没勾'}，这一行写着「私密」）")]
    driver.click = lambda ref: picked.append(ref)
    driver.touch, driver.looks_changed = lambda: True, lambda: False
    r, _, _, asked = agent_runner([D("open", target="计算器"), D("click", target="e1"), D("click", target="e1")], driver)
    r.start("做点事")
    wait_end(r)
    assert "勾上了" in asked[2]["done"][-1] and "没有变化" not in asked[2]["done"][-1]
    assert "本来就是勾上的" in " ".join(asked[3]["done"])


def test_no_change_on_screen_is_reported_to_the_model():
    driver = FakeDriver()
    driver.click = lambda ref: None
    r, _, _, asked = agent_runner([D("open", target="计算器"), D("click", target="e1")], driver)
    r.start("做点事")
    wait_end(r)
    assert asked[2]["done"][-1].endswith("（画面没有变化）")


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


def test_opening_failure_goes_back_to_the_model():
    r, _, _, asked = agent_runner([D("open", target="坏的"), D("fail", reason="打不开，没办法")])
    r.start("打开坏的")
    st = wait_end(r)
    assert st["status"] == "failed" and st["error"] == "打不开，没办法"
    assert "失败：打不开" in asked[1]["done"][-1]


def test_borrowing_the_users_window_goes_to_the_driver_and_a_retry_with_a_title_is_allowed():
    """借用户开着的窗口不走 open；借失败（几个窗口没说哪个）不记成「打开失败」，带上标题再借一次。"""
    r, driver, _, asked = agent_runner([D("open", target="Chrome", borrow=True),
                                        D("open", target="Chrome", borrow=True, window="恐龙"),
                                        D("finish", result="玩完了")])
    r.start("把 Chrome 里恐龙那个窗口搬过去玩")
    st = wait_end(r)
    assert st["status"] == "done"
    assert [c for c in driver.calls if c[0] in ("open", "borrow")] == [("borrow", "Chrome", ""), ("borrow", "Chrome", "恐龙")]
    assert asked[1]["done"][-1].startswith("借用 Chrome 的窗口 失败：") and "小恐龙" in asked[1]["done"][-1]
    assert asked[2]["done"][-1] == "借用 Chrome 的窗口"


def test_open_again_closes_its_own_program_and_reopens_it():
    """程序停在结束画面、没有重开的按钮：open 加 again 关掉重开，刚打开过同一个也不算「原样再开」。"""
    r, driver, _, asked = agent_runner([D("open", target="斗地主"), D("open", target="斗地主", again=True),
                                        D("finish", result="开了新一局")])
    r.start("打开斗地主再打一局")
    st = wait_end(r)
    assert st["status"] == "done"
    assert [c for c in driver.calls if c[0] in ("open", "reopen")] == [("open", "斗地主"), ("reopen", "斗地主")]
    assert asked[2]["done"][-1] == "重新打开 斗地主"


def test_a_borrowed_window_is_never_closed_and_reopened():
    from cyber_worker.engine.planner import Rejected, Situation
    from cyber_worker.engine.planner.tools.screen import on_screen
    with pytest.raises(Rejected, match="不能关掉重开"):
        on_screen("open", {"target": "Chrome", "borrow": True, "again": True}, Situation(task="x"))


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
    answers = [D("create_workflow", name="算一下", inputs={})]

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
    assert st["status"] == "stopped" and "新建工作流「算一下」" in st["note"]


def test_failed_step_says_why_on_the_chain():
    r, _, _, _ = agent_runner([D("open", target="坏的"), D("fail", reason="开不了")])
    r.start("做点事")
    st = wait_end(r)
    assert st["steps"][0]["failed"] and st["steps"][0]["think"] == "打不开"


def test_text_in_the_box_stays_out_of_the_step_name():
    lib, driver = FakeLibrary(), FakeDriver(page=(("e1", "输入框：banana"),))
    answers = [D("create_workflow", name="查", inputs={}), D("open", target="字典"), D("click", target="e1"),
               D("save_workflow"), D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("查")
    wait_end(r)
    assert lib.saved[3][0][0] == "点「输入框」"


def test_user_changing_the_content_midway_updates_what_is_typed():
    driver = FakeDriver()
    typed = []
    driver.type_char = typed.append
    answers = [D("create_workflow", name="写字", inputs={"内容": "周五"}), D("open", target="记事本"),
               D("type", text="{内容}", inputs={"内容": "周六"}), D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver)
    r.start("写周五")
    wait_end(r)
    assert "".join(typed) == "周六"


def test_outcome_is_judged_against_what_the_user_changed_it_to():
    goals = []
    lib, driver = FakeLibrary(), FakeDriver()
    answers = [D("create_workflow", name="x", inputs={}), D("open", target="y"), D("click", target="e1"), D("save_workflow"),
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


def test_batch_runs_in_one_answer_and_stops_at_a_failure():
    driver, typed = FakeDriver(page=(("e1", "输入框："), ("e2", "搜索"))), []
    driver.type_char = lambda ch: (typed.append(ch), driver.page.append((f"t{len(typed)}", ch)))
    driver.fail_on["e2"] = "按不下去"
    original = driver.press_key
    driver.press_key = lambda key: (original(key), driver.page.append(("k", "按了")))
    batch = D("steps", list=[{"tool": "click", "args": {"target": "e1"}}, {"tool": "type", "args": {"text": "好"}},
                             {"tool": "press_key", "args": {"key": "Enter"}}, {"tool": "click", "args": {"target": "e2"}},
                             {"tool": "press_key", "args": {"key": "Tab"}}])
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="记事本", inputs={}), batch, D("finish", result="好")],
                                  driver)
    r.start("写")
    st = wait_end(r)
    assert st["status"] == "done"
    assert len(asked) == 3  # 只问了三次模型
    assert typed == ["好"] and ("key", "Enter") in driver.calls and ("key", "Tab") not in driver.calls  # 失败后不再往下做
    assert ("open", "记事本") in driver.calls  # 新建后不用问就打开


def test_run_of_plain_keys_only_looks_at_the_last_one():
    driver = FakeDriver()
    keys = [{"tool": "press_key", "args": {"key": k}} for k in ("Right", "Right", "Down", "Enter", "cmd+a", "Up")]
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="游戏", inputs={}), D("steps", list=keys),
                                   D("finish", result="好")], driver)
    r.start("走")
    wait_end(r)
    sent = [c for c in driver.calls if c[0] in ("tap", "key")]
    # 回车和组合键要看结果，单独的 Up 没有下一下可连
    assert sent == [("tap", "Right"), ("tap", "Right"), ("key", "Down"), ("key", "Enter"), ("key", "cmd+a"), ("key", "Up")]
    assert len(asked) == 3


def test_a_program_that_quits_after_a_click_is_not_clicked_again():
    driver = FakeDriver()
    driver.gone = lambda: ("click", "e1") in driver.calls
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="记事本", inputs={}), D("click", target="e1"),
                                   D("finish", result="好")], driver)
    r.start("保存")
    wait_end(r)
    assert any("程序就退出了" in x for x in asked[-1]["done"])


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


def test_typed_text_that_did_not_land_is_a_failure():
    driver = FakeDriver()
    driver.wrong = "别的字"
    r, driver, _, asked = agent_runner(_built(D("type", text="你好")), driver)
    r.start("试试")
    wait_end(r)
    assert any("失败" in x and "别的字" in x for x in asked[-1]["done"])


def test_open_retries_with_the_name_the_user_said():
    driver = FakeDriver()
    def open_(target):
        driver.calls.append(("open", target))
        if target != "练习扫雷":
            raise LiveError(f"这台电脑上没找到「{target}」这个程序")
    driver.open = open_
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="扫雷", inputs={}), D("finish", result="好")], driver)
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
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="贪吃蛇", inputs={}), D("fail", reason="开着")], driver)
    r.start("跟我玩一下贪吃蛇")
    wait_end(r)
    assert driver.calls == [("open", "贪吃蛇")]
    assert any("贪吃蛇已经开着了" in x for x in asked[-1]["done"])


def test_a_batched_type_with_new_inputs_types_the_new_content():
    driver = FakeDriver(page=(("e1", "输入框："), ("e2", "发表")))
    batch = D("steps", list=[{"tool": "click", "args": {"target": "e1"}},
                             {"tool": "type", "args": {"text": "{内容}", "inputs": {"内容": "今天下雨了"}}},
                             {"tool": "click", "args": {"target": "e2"}}])
    r, _, _, _ = agent_runner([D("create_workflow", name="x", app="朋友圈", inputs={"内容": "今天天气真好"}), batch,
                               D("finish", result="发了")], driver)
    r.start("发一条：今天天气真好")
    wait_end(r)
    assert "".join(c[1] for c in driver.calls if c[0] == "type") == "今天下雨了"


def test_many_single_presses_get_one_hint_but_still_run():
    driver = FakeDriver(page=(("e1", "面朝东：前方通路"),))
    plan = [D("create_workflow", name="x", app="游戏", inputs={})] + [D("press_key", key="Up")] * 6 + [D("finish", result="好")]
    r, _, _, asked = agent_runner(plan, driver)
    r.start("走迷宫")
    wait_end(r)
    assert len([c for c in driver.calls if c[0] in ("key", "tap")]) == 6
    assert sum("一下一下做了好几次" in x for x in asked[-1]["done"]) == 1
    assert asked[-1]["thoughts"][-1] and len(asked[-1]["thoughts"]) <= 3


def test_an_opened_program_sits_in_the_middle_of_the_live_screen():
    """程序窗口摆到虚拟屏正中；比屏幕大就在虚拟屏上缩到放得下（不在你的屏幕上改），不让缩就贴左上角。"""
    from cyber_worker.automation.live import EDGE, LiveError, place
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


def test_a_clear_button_that_changes_nothing_does_not_stop_the_batch():
    """计算器已经是 0 再按「全部清除」：画面不变是本来就空，接着连点；别的按钮没变化照旧停下。"""
    class Still(FakeDriver):
        def click(self, ref):
            self.calls.append(("click", ref))  # 按了，画面不变

    driver = Still(page=(("e1", "全部清除"), ("e2", "1"), ("e3", "加")))
    r, _, _, asked = agent_runner([
        D("create_workflow", name="x", app="计算器", inputs={}),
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
    from cyber_worker.automation.live import new_texts
    before = {"e1": "全部清除", "e2": "显示：4+4"}
    after = {"e1": "全部清除", "e2": "8", "e3": "很长很长的一整段说明文字，超过了二十四个字所以不算结果的那种内容"}
    assert new_texts(before, after) == "（新出现：8）"
    assert new_texts(before, before) == ""


def test_what_disappeared_is_named_when_nothing_new_shows_up():
    from cyber_worker.automation.live import new_texts
    before = {"e1": "回收站", "e2": "报税材料", "e3": "12-30 22:14 删的", "e4": "恢复"}
    assert new_texts(before, {"e1": "回收站", "e4": "恢复"}) == "（不见了：报税材料、12-30 22:14 删的）"
    assert new_texts({f"e{i}": f"第 {i} 条" for i in range(20)}, {"e1": "第 1 条"}) == ""  # 整块换掉了：不一一列


def test_seats_left_are_not_unfinished_work():
    from cyber_worker.automation.agent.guards.finish import left_on_screen
    assert left_on_screen("飞鱼班合适", ["本期还剩 2 个名额"]) == ""
    assert left_on_screen("还剩 3 个没填，你来填", ["还剩 3 个"]) == ""  # 回答里已经说了
    assert left_on_screen("都填好了", ["还空着 3 格"]) == "还空着 3 格"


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

        def query(self, what, name=""):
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


def test_answers_after_a_card_drop_where_the_card_is():
    from cyber_worker.automation.live import drop_pointers
    assert drop_pointers("分类第一页共 36 条，列在上面了，点标题就能打开。一共 313 页。") == "分类第一页共 36 条，一共 313 页。"
    assert drop_pointers("HN 最新页 30 条帖子，列在上面了，点标题就能打开。") == "HN 最新页 30 条帖子。"
    assert drop_pointers("分析好了，731 个分镜。\n\n开头是采访。") == "分析好了，731 个分镜。\n\n开头是采访。"
    assert drop_pointers("都在下面 👇") == "都在下面 👇"  # 删完什么都不剩：原样


def test_an_answer_pointing_below_at_nothing_is_sent_back():
    from cyber_worker.automation.live import gives_nothing

    assert gives_nothing("第 1 页 36 条视频列表抓好了，标题和链接都在下面 👇")
    assert gives_nothing("就在刚才那条消息里，往上翻就能看到。")
    assert not gives_nothing("如下：\n1. 视频1 — https://ex.com/1\n2. 视频2 — https://ex.com/2")
    assert not gives_nothing("第 1 页一共 36 条，一共 313 页。")


def test_several_app_changes_run_at_once_into_one_card():
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner, Run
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


def test_with_change_notifications_the_screen_is_read_once_per_burst_and_waits_for_loading():
    """程序自己报变化时：一阵变化安静下来才读一次（不再隔 0.1 秒重读），网页还在加载就等它加载完，一闪就没的字照样记下。"""
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner, new_texts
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

    from cyber_worker.automation.live import LiveRunner
    driver = NS(elements=lambda: [("e1", "提交")], next_change=lambda t: False)
    r = LiveRunner(None, sleep=lambda s: None)
    assert r._settled(driver, {"e1": "提交"}) is True


def test_secrets_are_sealed_for_the_model_and_typed_only_on_their_site():
    from cyber_worker.automation.live import Run, seal
    from cyber_worker.automation.workers import Worker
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
    from cyber_worker.automation.live import Run
    from cyber_worker.automation.workers import Worker
    r = LiveRunner(None)
    w = Worker("w1", run=Run("r1", "登录"), driver=type("D", (), {"where": lambda self: ("b", "example.com")})())
    w.run.status = "waiting"
    r._workers, r._focus = {"w1": w}, "w1"
    assert r.give_secrets("w1", {"验证码": "4821"}) == [] and "验证码是「4821」" in w.inbox.get_nowait()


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


def test_going_back_waits_for_the_new_page_and_says_whether_it_changed():
    """按完后退新页面要过一会儿才出来：等它出来再往下，不然模型看到旧页会再退一次。"""
    class Slow(FakeDriver):
        pressed, looks = False, 0

        def press_key(self, key):
            super().press_key(key)
            self.pressed = True

        def elements(self):
            if self.pressed:
                self.looks += 1
            return [("e9", "设置首页")] if self.looks > 3 else [("e1", "显示")]

    r, _, _, asked = agent_runner(_built(D("go_back")), Slow())
    r.start("后退")
    wait_end(r)
    back = next(x for x in asked[-1]["done"] if x.startswith("后退"))
    assert "设置首页" in back and "没有变化" not in back

    r, _, _, asked = agent_runner(_built(D("go_back")), FakeDriver(page=(("e1", "首页"),)))
    r.start("后退")
    wait_end(r)
    assert "后退（画面没有变化）" in asked[-1]["done"]


def test_window_box_follows_the_program_window():
    class Framed(FakeDriver):
        def frame(self):
            return (1920.0 + 480, 270.0, 960.0, 540.0)

    r, *_ = agent_runner(_built(D("click", target="e1")), Framed())
    r.start("点一下")
    st = wait_end(r)
    assert st["window"] == (0.25, 0.25, 0.5, 0.5)


def test_a_first_burst_that_changed_no_text_keeps_waiting_for_the_page_that_comes_after():
    """点完先来一阵无关的变化（焦点框），字没变：接着等，新网页出来了才算结果，不说「画面没有变化」。"""
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner
    reads = iter([{"e1": "76 comments"}, {"e9": "wcfields 48 minutes ago"}, {"e9": "wcfields 48 minutes ago"}])
    changes = iter([True, True, False])
    driver = NS(elements=lambda: list(next(reads).items()), next_change=lambda t: next(changes),
                loading=lambda: False, rect=lambda ref: None, geometry=lambda: NS(x=0.0, y=0.0, scale=1.0),
                capture=lambda: None)
    r = LiveRunner(None, sleep=lambda s: None)
    assert r._settled(driver, {"e1": "76 comments"}) is False
    assert "e9" in r._after


def test_a_spot_clicked_before_counts_again_once_its_picture_was_replaced():
    """选错了换一批新图：同一个位置已经是另一张图，点过的记录作废，照样能点。"""
    from types import SimpleNamespace as NS

    from cyber_worker.automation.live import LiveRunner, Run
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


def test_a_borrowed_window_gets_the_standard_size_on_the_virtual_display():
    """借来的窗口先搬上虚拟屏，再改成和助手浏览器一样大，再居中。"""
    from cyber_worker.automation.agent.tools.screen import STANDARD
    r, driver, _, _ = agent_runner([D("open", target="Chrome", borrow=True, window="恐龙"), D("finish", result="好了")])
    r.start("把 Chrome 里恐龙那个窗口搬过去")
    assert wait_end(r)["status"] == "done"
    assert driver.size == STANDARD


def test_a_borrowed_phone_is_dressed_instead_of_centred():
    """投屏的手机 / 平板不按标准大小、也不居中：交给设备自己的摆法（菜单栏和输入条之间，套外壳）；步骤名是借来的那台。"""
    r, driver, _, _ = agent_runner([D("open", target="手机", borrow=True, window="手机"), D("finish", result="好了")])
    driver.touch = lambda: True
    driver.device_label = lambda: "手机（测试机）"
    dressed: list = []
    driver.dress = dressed.append
    r.start("把手机借进直播窗")
    end = wait_end(r)
    assert end["status"] == "done" and any("手机（测试机）" in s["name"] for s in end["steps"]), end["steps"]
    assert len(dressed) == 1


def test_a_scroll_on_a_phone_is_named_after_the_finger():
    """手机 / 平板上没有滚轮：步骤名照手指走的方向写（往下看 = 手指往上划）。"""
    r, driver, _, _ = agent_runner([D("open", target="手机", borrow=True, window="手机"), D("scroll", direction="down"),
                                    D("scroll", direction="up", edge=True), D("finish", result="好了")])
    driver.touch = lambda: True
    driver.dress = lambda _screen: None
    r.start("把手机借进直播窗，往下刷一下再回到顶上")
    assert [s["name"] for s in wait_end(r)["steps"]][1:3] == ["往上划", "划到顶"]


def test_a_swipe_on_a_phone_goes_to_the_driver_and_a_locked_phone_is_reported():
    """swipe 的方向就是手指的方向；借来的手机设了密码，这一步的结果里说要用户解开。"""
    r, driver, _, asked = agent_runner([D("open", target="手机", borrow=True, window="手机"),
                                        D("swipe", direction="up", **{"from": [500, 900]}), D("finish", result="好了")])
    driver.touch = lambda: True
    driver.dress = lambda _screen: None
    driver.unlock_device = lambda: "要用户解开"
    swiped: list = []
    driver.finger_swipe = lambda *a: swiped.append(a)
    r.start("把手机借进直播窗，往上划一下")
    steps = wait_end(r)["steps"]
    assert swiped == [("up", (0.5, 0.9), None)] and steps[1]["name"] == "往上划"
    assert asked[1]["done"][-1].endswith("（要用户解开）") and asked[2]["done"][-1].startswith("手指往上划")


class SoundTap:
    """假的按程序收声：记下名单的每次变化。"""

    made: ClassVar[list] = []

    def __init__(self, pids, on_audio):
        self.names, self.on_audio, self.stopped = [set(pids)], on_audio, False
        SoundTap.made.append(self)

    def follow(self, pids):
        if set(pids) != self.names[-1]:
            self.names.append(set(pids))

    def stop(self):
        self.stopped = True


def test_a_borrowed_phones_sound_goes_into_the_recording(monkeypatch):
    """借进来的手机在放声音：按投屏程序收下来，送进这件事的录像和推流；这件事结束就不再收。"""
    SoundTap.made = []
    r, driver, _, _ = agent_runner([D("open", target="手机", borrow=True, window="手机"), D("finish", result="好了")])
    monkeypatch.setattr(r, "_process_sound", SoundTap)
    driver.touch = lambda: True
    driver.dress = lambda _screen: None
    driver.shown_pids = lambda: {321}
    heard: list = []
    r.audio.subscribe(lambda at, pcm: heard.append(at))  # 在推流：有人听
    r.start("把手机借进直播窗")
    assert wait_end(r)["status"] == "done"
    assert [t.names[0] for t in SoundTap.made] == [{321}] and SoundTap.made[0].stopped
    SoundTap.made[0].on_audio(1.0, np.zeros((4, 2), "int16"))
    assert heard == [1.0]


def test_any_program_on_the_screen_is_heard_and_the_list_follows_it(monkeypatch):
    """不只是手机：屏幕上的任何程序（浏览器放网页视频）都收；换了程序名单跟着换，游戏自己在收的不重复收。"""
    from cyber_worker.automation.agent import capture

    monkeypatch.setattr(capture, "SOUND_TICK", 0.01)
    SoundTap.made = []
    r, driver, _, _ = agent_runner([D("open", target="浏览器"), D("finish", result="好了")])
    monkeypatch.setattr(r, "_process_sound", SoundTap)
    shown = {100}
    driver.shown_pids = lambda: set(shown)
    r.audio.subscribe(lambda at, pcm: None)
    real = r._program_sound

    def started():
        real()
        shown.add(200)
        r._w.own_sound.add(200)   # 游戏那条路在收 200
        shown.add(300)
        time.sleep(0.1)

    monkeypatch.setattr(r, "_program_sound", started)
    r.start("打开浏览器放个视频")
    assert wait_end(r)["status"] == "done"
    tap = SoundTap.made[0]
    assert tap.names[0] == {100} and tap.names[-1] == {100, 300} and tap.stopped


def test_words_from_a_chat_app_carry_where_they_came_from():
    """聊天软件发来的话：开的任务带上来自哪里，页面写「来自 Telegram」；这里打的不带。"""
    r, _driver, _display, _asked = agent_runner([])
    text = "看看这张图（附图：截图编号 chat/2026-12-11/ab.jpg）"
    r.came_from(text, "Telegram")
    r.say(text)
    wait_end(r)
    assert r.state()["source"] == "Telegram"
    r.say("再看一下")
    wait_end(r)
    assert r.state()["source"] == ""


def test_a_window_that_resizes_itself_after_placing_is_centred_again(monkeypatch):
    """投屏窗口改完大小会自己按宽高比再调：按调完的大小再居中。"""
    from cyber_worker.automation.agent.tools import screen as screen_tools
    from cyber_worker.automation.live import place
    monkeypatch.setattr(screen_tools, "RESIZE_SETTLE", 0)
    screen = (2000.0, 0.0, 1600.0, 1000.0)

    class Keeps(FakeDriver):
        def __init__(self):
            super().__init__()
            self.calls = 0

        def frame(self):
            self.calls += 1
            return (10.0, 10.0, 800.0, 600.0) if self.calls == 1 else (2400.0, 200.0, 500.0, 600.0)

    w = Keeps()
    assert place(w, screen)[:2] == (2550.0, 200.0)


def test_clicking_into_a_field_that_shows_no_change_keeps_the_batch_going():
    # 已经选中的输入框再点一下，画面不变：接着往里打字，不该整串停下
    driver, typed = FakeDriver(page=(("e1", "输入框（已选中）：5189"), ("e2", "提交验证"))), []
    driver.type_char = lambda ch: (typed.append(ch), driver.page.append((f"t{len(typed)}", ch)))
    driver.click = lambda ref: driver.calls.append(("click", ref))  # 点了画面不变
    batch = D("steps", list=[{"tool": "click", "args": {"target": "e1"}}, {"tool": "type", "args": {"text": "26"}}])
    r, _, _, _ = agent_runner([D("create_workflow", name="x", app="浏览器", inputs={}), batch, D("finish", result="好")],
                              driver)
    r.start("验证码填 26")
    wait_end(r)
    assert typed == ["2", "6"]


def test_a_program_the_user_has_open_is_asked_about_not_shown_as_a_failure():
    from cyber_worker.automation.agent.base import ProgramInUse
    from cyber_worker.engine.planner import Rejected, Situation, check

    def busy(target):
        raise ProgramInUse(f"{target}已经开着了")

    driver = FakeDriver()
    driver.open = busy
    r, _, _, asked = agent_runner([D("open", target="贪吃蛇"), D("finish", result="好")], driver)
    r.start("看看贪吃蛇")
    st = wait_end(r)
    step = next(s for s in st["steps"] if "贪吃蛇" in s["name"])
    assert not step.get("failed") and "你正开着" in step["name"]
    done = next(x for x in asked[-1]["done"] if "贪吃蛇" in x)
    assert "borrow: true" in done and "失败" not in done
    with pytest.raises(Rejected, match="ask_user"):  # 原样再开一遍不行
        check({"tool": "open", "args": {"target": "贪吃蛇"}, "think": "再开"}, Situation(task="看看贪吃蛇", done=(done,)))
    copy = {"target": "贪吃蛇", "new": True}  # 另开一份可以；不能同时又借
    assert check({"tool": "open", "args": copy, "think": "另开"}, Situation(task="看看贪吃蛇", done=(done,))).args["new"]
    with pytest.raises(Rejected, match="只能写一个"):
        check({"tool": "open", "args": {**copy, "borrow": True}, "think": "另开"}, Situation(task="看看贪吃蛇"))


def test_another_copy_of_a_program_the_user_has_open():
    driver = FakeDriver()
    r, _, _, asked = agent_runner([D("open", target="终端", new=True), D("finish", result="好")], driver)
    r.start("新开一个终端窗口看看")
    wait_end(r)
    assert ("open_copy", "终端") in driver.calls and ("open", "终端") not in driver.calls
    assert any("新开一个 终端" in x for x in asked[-1]["done"])
