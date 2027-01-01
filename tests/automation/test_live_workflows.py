"""Building, saving and replaying workflows."""

from __future__ import annotations

import time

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
    _typed,
    agent_runner,
    names,
    runner,
    tidied_runner,
    wait_end,
)

from cyber_worker.automation import control
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.live import (
    LiveRunner,
    Recorded,
    Recording,
    just_moves,
)


def soon(got, seconds: float = 5):
    """交差以后在后台做的事：等到它做完。"""
    end = time.time() + seconds
    while time.time() < end and not got():
        time.sleep(0.01)
    return got()


def test_no_workflow_builds_records_and_saves():
    t, lib = FakeTarget(), FakeLibrary()
    r, d = runner(t, lib)
    r.start("打开计算器算一下 1+1")
    st = wait_end(r)
    assert st["status"] == "done" and st["result"] == "2" and st["workflow_id"]
    assert names(st)[0] == "没有现成工作流，要新建"
    assert "新建工作流「计算器算术」" in names(st) and names(st)[-1] == "保存工作流"
    assert t.pressed == ["全部清除", "字:1", "字:+", "字:1", "等于"]
    # 存下来的是固定步骤 + 变量，不是这次的 1+1
    assert soon(lambda: lib.saved)  # 交差以后在后台存
    assert lib.saved[3] == [("按 AC", "", True), ("输入 {算式}", "{算式}", False), ("按 =", "", True)]
    assert t.closed and d.stopped


def test_existing_workflow_is_reused_by_filling_the_variable():
    t, lib = FakeTarget(shown="96"), FakeLibrary(existing="calculator/workflows/x.yaml")
    r, _ = runner(t, lib)
    r.start("再算一下 12×8")
    st = wait_end(r)
    assert st["status"] == "done" and st["result"] == "96"
    assert names(st)[0] == "找到现成工作流「计算器算术」"
    assert "保存工作流" not in names(st) and lib.saved is None
    assert lib.replayed[1] == {"算式": "12×8"}
    assert names(st)[3:6] == ["按 AC", "输入 12×8", "按 ="]  # 一步里打很多字，只算一步
    assert "没有用模型" in st["note"]


def test_wrong_result_never_saves_a_workflow():
    t, lib = FakeTarget(shown="3"), FakeLibrary()
    r, d = runner(t, lib)
    r.start("1+1")
    st = wait_end(r)
    assert st["status"] == "failed" and "3" in st["error"] and st["hint"]
    assert lib.saved is None and t.closed and d.stopped


def test_building_a_workflow_tells_the_page_each_typed_char_too():
    r, _ = runner(FakeTarget(shown="2"), FakeLibrary())
    r.start("算一下 1+1")
    assert _typed(wait_end(r)) == ["1+1"]


def test_agent_looks_for_existing_workflows_first_and_reuses_one():
    lib = FakeLibrary()
    lib.ops = ("群里发消息",)
    r, driver, _display, asked = agent_runner(
        [D("reuse_workflow", workflow="群里发消息", inputs={"消息内容": "好"}), D("finish", result="发好了")], library=lib)
    r.start("在家庭群说好")
    st = wait_end(r)
    assert st["steps"][0]["name"] == "找到能用的工作流「群里发消息」"
    assert asked[0]["operations"] == ("群里发消息",)
    assert lib.ran == ("群里发消息", {"消息内容": "好"})
    assert "回放工作流「群里发消息」（消息内容=好）：做完了" in asked[1]["done"][-1]
    assert st["live"] is False and driver.calls == []  # 回放不用开虚拟屏


@pytest.mark.parametrize("opens", [False, True])
def test_a_site_that_does_not_open_is_not_a_failed_replay(opens):
    """网站没打开：步骤还没走，不记成工作流失败；打开了才照回放的结果记。"""
    lib = FakeLibrary()
    lib.ops, lib.backstage = ("搜片",), lambda name: ("w1", "https://example.com" if opens else "坏的")
    lib.result = ("failed", "画面对不上")
    answers = [D("reuse_workflow", workflow="搜片", inputs={"算式": "1"}), D("finish", result="没搜成")]
    r, _, _, asked = agent_runner(answers, FakeDriver(), lib)
    r.start("搜一下")
    wait_end(r)
    assert lib.replays == ([False] if opens else [])
    assert ("画面对不上" if opens else "打不开") in asked[1]["done"][-1]


def test_new_workflow_is_really_saved_with_the_steps_that_worked():
    """新建的工作流真的存下来：只存起作用的步骤，用到的变量才算变量。"""
    lib = FakeLibrary()
    driver = FakeDriver()
    driver.fail_on["e2"] = "按不下去"
    r, _, _, asked = agent_runner([
        D("create_workflow", name="写点字", inputs={"内容": "你好", "没用上": "x"}, description="写一句话"),
        D("open", target="记事本"), D("click", target="e2"), D("click", target="e1"), D("type", text="{内容}"),
        D("press_key", key="Enter"), D("save_workflow"), D("finish", result="写好了")], driver, lib)
    original = driver.press_key

    def press(key):
        original(key)
        driver.page.append(("k", "换行了"))

    driver.press_key, driver.type_char = press, lambda ch: driver.page.append((f"t{len(driver.page)}", ch))
    r.start("写一句你好")
    st = wait_end(r)
    assert st["status"] == "done"
    assert soon(lambda: lib.saved)  # 交差以后在后台存
    name, app, anchor, steps = lib.saved
    assert (name, app) == ("写点字", "测试程序") and anchor == (0.0, 0.0, 100.0, 28.0)
    assert [s[0] for s in steps] == ["点「1」", "输入 {内容}", "按 Enter"]  # 按不下去的 e2 没存
    assert lib.saved_variables == ("内容",) and lib.saved_key == ["", "", "enter"]
    assert any(x.startswith("保存工作流「写点字」：存好了") for x in asked[-1]["done"])


def test_steps_that_changed_nothing_are_not_saved():
    lib, driver = FakeLibrary(), FakeDriver()
    driver.click = lambda ref: None
    r, _, _, _ = agent_runner([D("create_workflow", name="x", inputs={}), D("open", target="y"), D("click", target="e1"),
                               D("save_workflow"), D("fail", reason="没东西")], driver, lib)
    r.start("做点事")
    wait_end(r)
    assert lib.saved is None  # 一步都没起作用：不存空工作流


def test_a_submit_click_is_saved_even_when_nothing_visible_changed():
    lib, driver = FakeLibrary(), FakeDriver(page=(("e1", "注册"), ("e2", "用户名")))
    driver.click = lambda ref: None  # 注册成功也没有提示
    r, _, _, _ = agent_runner([D("create_workflow", name="x", inputs={}), D("open", target="y"), D("click", target="e1"),
                               D("save_workflow"), D("finish", result="好")], driver, lib)
    r.start("注册")
    wait_end(r)
    assert soon(lambda: lib.saved)  # 交差以后在后台存
    assert lib.saved and [s[0] for s in lib.saved[3]] == ["点「注册」"]


def test_workflow_of_a_run_that_did_not_succeed_is_dropped():
    lib, driver = FakeLibrary(), FakeDriver()
    r = LiveRunner(lambda: (FakeDisplay(), FakeTarget()), lib, sleep=lambda s: None, agent=lambda: (FakeDisplay(), driver),
                   plan=_scripted([D("create_workflow", name="x", inputs={}), D("open", target="y"), D("click", target="e1"),
                                   D("save_workflow"), D("finish", result="其实没做成")]), judge=lambda g, a: "not_possible")
    r.start("做点事")
    wait_end(r)
    assert lib.discarded == "calculator/workflows/x.yaml"


def test_input_box_is_saved_by_position_not_by_image():
    """真跑发现的：输入框里的字每次不同，按图找不到，回放第一步就失败。"""
    lib, driver = FakeLibrary(), FakeDriver(page=(("e1", "输入框："), ("e2", "保存")))
    answers = [D("create_workflow", name="写字", inputs={"内容": "好"}), D("open", target="记事本"), D("click", target="e1"),
               D("click", target="e2"), D("save_workflow"), D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("写一句好")
    wait_end(r)
    assert soon(lambda: lib.saved)  # 交差以后在后台存
    assert [(s[0], s[2]) for s in lib.saved[3]] == [("点「输入框」", False), ("点「保存」", True)]  # 第二项：有没有按图


def test_only_opening_a_program_is_not_a_failed_save():
    lib = FakeLibrary()
    answers = [D("create_workflow", name="开", inputs={}), D("open", target="时钟"), D("save_workflow"), D("finish",
                                                                                                        result="开了")]
    r, _, _, _ = agent_runner(answers, library=lib)
    r.start("打开时钟")
    st = wait_end(r)
    assert lib.saved is None and not any(s["failed"] for s in st["steps"])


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

    rec = Recording()
    rec.geo, rec.reference = WindowGeometry(0.0, 0.0, 600.0, 400.0, scale=1.0, handle=1), base
    rec.steps.append(Recorded("点", base, (0.0, 0.0, 10.0, 10.0), base[:10, :10]))
    _x, y, w, h = rec.anchor(Shots())
    assert y >= 28 and w > 0 and h > 0  # 避开了变化的标题


def test_only_steps_the_tidy_keeps_are_saved():
    lib, seen = FakeLibrary(), {}
    def keep(goal, labels, log):
        seen.update(goal=goal, labels=labels)
        return [2]
    r = tidied_runner(lib, keep)
    r.start("写")
    wait_end(r)
    assert soon(lambda: lib.saved)  # 交差以后在后台挑步骤、存
    assert seen["goal"] == "写" and len(seen["labels"]) == 2
    assert lib.saved and lib.saved[0] == "写" and len(lib.saved[3]) == 1


@pytest.mark.parametrize("answer", [[], None])  # 没值得存的、判断不了：都不存
def test_nothing_is_saved_without_a_kept_step(answer):
    lib = FakeLibrary()
    r = tidied_runner(lib, lambda *_: answer)
    r.start("写")
    st = wait_end(r)
    assert st["status"] == "done" and not lib.saved


def test_a_button_that_repeats_on_every_row_ends_the_fixed_path():
    shot = np.zeros((100, 200, 3), np.uint8)
    for top in (10, 60):  # 两行一样的按钮
        shot[top:top + 20, 20:60] = 200
        shot[top + 5:top + 15, 30:50] = 50
    rec = Recording()
    rec.geo = WindowGeometry(0, 0, 200, 100, scale=1.0)
    rec.steps.append(Recorded("点「打开」", shot))
    rec.click("点「加入购物车」", shot, (20, 10, 40, 20))
    rec.click("点「去结算」", shot, (0, 0, 10, 10))
    assert rec.steps[1].lookalike and [s.label for s in rec.fixed({})] == ["点「打开」"]


def test_fail_does_not_save():
    lib, driver = FakeLibrary(), FakeDriver()
    answers = [D("create_workflow", name="写", app="记事本", inputs={}), D("click", target="e1"), D("fail", reason="不行")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("写")
    wait_end(r)
    assert lib.saved is None


def test_workflow_keeps_only_the_fixed_path():
    """点到这次内容（搜索结果里的「外滩」）就不再存：下次内容不同，那一步回放不了，交给模型。"""
    lib = FakeLibrary()
    driver = FakeDriver(page=(("e1", "搜索"), ("e2", "外滩、上海市"), ("e3", "详情")))
    driver.type_char = lambda ch: driver.page.append(("t", ch))
    answers = [D("create_workflow", name="搜地点", app="地图", inputs={"地点": "外滩"}), D("click", target="e1"),
               D("type", text="{地点}"), D("click", target="e2"), D("click", target="e3"), D("finish", result="到了")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("搜外滩")
    wait_end(r)
    assert soon(lambda: lib.saved)  # 交差以后在后台存
    assert [s[0] for s in lib.saved[3]] == ["点「搜索」", "输入 {地点}"]


def test_task_across_programs_is_done_but_not_saved_as_a_workflow():
    """工作流只记一个窗口：跨程序存下来，回放会点错地方。"""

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
            return "x/workflows/x.yaml"

    r, _, _, _ = agent_runner([
        D("create_workflow", name="抄结果"), D("open", target="计算器"), D("click", target="e1"),
        D("open", target="文本编辑"), D("click", target="e2"), D("finish", result="好了")], TwoApps(), Lib())
    r.start("算完写下来")
    st = wait_end(r)
    assert st["status"] == "done" and st["note"] == "好了" and saved == []


def test_a_run_of_only_arrow_keys_is_not_kept_as_a_workflow():
    shot = np.zeros((2, 2, 3), np.uint8)
    assert just_moves([Recorded("按 Up", shot, key="up")] * 10)
    assert not just_moves([Recorded("按 Up", shot, key="up")] * 3)
    assert not just_moves([Recorded("按 Up", shot, key="up")] * 9 + [Recorded("按 Enter", shot, key="enter")])


def test_a_named_workflow_runs_without_asking_the_model():
    """起始窗口的例子点名要跑的工作流：先打开工作流的起点（网址），在虚拟屏里回放，不问模型；工作流自己的「结束」照实交回。"""
    class Named(FakeLibrary):
        def replay(self, workflow_id, variables, io, gate, task=""):
            self.replayed = (workflow_id, variables)
            return self.result

    lib = Named()
    lib.back = {"给本项目点个赞": ("github/workflows/star.yaml", "https://github.com/x/y")}
    lib.result = ("ok", "已经赞过了")
    r, driver, _, asked = agent_runner([D("finish", result="不该问到我")], library=lib)
    r.say("打开 GitHub，给本项目点个赞", workflow="给本项目点个赞")
    st = wait_end(r)
    assert st["status"] == "done" and st["note"] == "已经赞过了" and asked == []
    assert ("open", "https://github.com/x/y") in driver.calls and lib.replayed == ("github/workflows/star.yaml", {})
    lib.back["搜"] = ("a/workflows/s.yaml", "https://a.test/?q={词}")
    lib.result = ("ok", "搜好了")
    r.dispatch("用工作流「搜」做一遍", "搜", {"词": "天气"})
    wait_end(r)
    assert ("open", "https://a.test/?q=天气") in driver.calls and lib.replayed == ("a/workflows/s.yaml", {"词": "天气"})
    r.say("搜：下雨", workflow="搜", inputs={"词": "下雨"})  # 新手引导的例子：在聊天里点名，也带着变量
    wait_end(r)
    assert lib.replayed == ("a/workflows/s.yaml", {"词": "下雨"})
    lib.replays.clear()
    lib.replays.append(True)
    lib.result = ("ended", "要先登录 GitHub")
    r.say("打开 GitHub，给本项目点个赞", workflow="给本项目点个赞")
    st = wait_end(r)
    assert st["status"] == "failed" and st["error"] == "要先登录 GitHub"
    assert lib.replays == [True, True]  # 工作流自己判断该停：不算回放对不上，不会被停用


def test_a_named_workflow_that_needs_a_login_asks_the_usual_way_then_runs_again():
    """停在没登录：接到平常的登录流程（问你怎么登），登好了再跑一遍工作流；不登就到这里。"""
    class Named(FakeLibrary):
        def replay(self, workflow_id, variables, io, gate, task=""):
            self.times = getattr(self, "times", 0) + 1
            return ("login", "要先登录 GitHub 才能点赞。") if self.times == 1 else ("ok", "点好了")

    lib = Named()
    lib.back = {"点赞": ("github/workflows/star.yaml", "https://github.com/x/y")}
    ask = D("ask_user", question="登录 GitHub 才能点赞，怎么登？",
            options=[{"title": "我来操作", "takeover": True}, {"title": "不登了"}])
    r, _, _, asked = agent_runner([ask, D("reuse_workflow", workflow="点赞"), D("finish", result="点好了")], library=lib)
    r.say("打开 GitHub 点个赞", workflow="点赞")

    def until(status):
        end = time.monotonic() + 3
        while r.state()["status"] != status and time.monotonic() < end:
            time.sleep(0.02)
        return r.state()["status"] == status
    assert until("waiting")
    assert any("要先登录 GitHub" in x and "ask_user" in x and "reuse_workflow" in x for x in asked[0]["done"])
    r.say("我来操作")
    assert until("done") and lib.times == 2 and lib.replays == [True, True]


def test_a_named_workflow_without_its_own_result_is_looked_at_before_saying_done():
    lib = FakeLibrary()
    lib.back = {"搜": ("a/workflows/s.yaml", "https://a.test/?q={词}")}
    lib.replay = lambda *a: ("ok", "")
    r, _, _, asked = agent_runner([D("finish", result="搜到 3 条：甲、乙、丙")], library=lib)
    r.dispatch("用工作流「搜」做一遍", "搜", {"词": "天气"})
    st = wait_end(r)
    assert st["note"] == "搜到 3 条：甲、乙、丙" and st["workflow_id"] == "a/workflows/s.yaml"
    assert any("先对照用户要的看画面" in x for x in asked[0]["done"])
    driver = FakeDriver()
    driver.elements = lambda: [("e1", "系统安全验证"), ("e2", "请输入验证码：")]
    r, *_ = agent_runner([D("finish", result="没搜到，卡在安全验证")], driver, library=lib)
    r.dispatch("用工作流「搜」做一遍", "搜", {"词": "天气"})
    st = wait_end(r)
    assert st["status"] == "failed" and st["error"] == "没搜到，卡在安全验证"
    driver.frame = lambda: (2000.0, 80.0, 900.0, 600.0)  # 那几个字在窗口最上面：是另一个标签页的名字，不算
    r, *_ = agent_runner([D("finish", result="搜到 3 条")], driver, library=lib)
    r.dispatch("用工作流「搜」做一遍", "搜", {"词": "天气"})
    assert wait_end(r)["status"] == "done"


def test_a_workflow_stopped_by_a_check_goes_on_another_way():
    """停在安全验证：交给助手换别的办法，弄到了就算做成，那个网页还停在验证上也不管。"""
    lib = FakeLibrary()
    lib.back = {"搜": ("a/workflows/s.yaml", "https://a.test/?q={词}")}
    lib.replay = lambda *a: ("ended", f"步骤走完了，但画面上是「系统安全验证」：{control.HELD_UP}，这次没做成")
    driver = FakeDriver()
    driver.elements = lambda: [("e1", "系统安全验证")]
    plans = [D("click", target="e1"), D("finish", result="在另一个网站找到 2 条：甲、乙")]
    r, _, _, asked = agent_runner(plans, driver, library=lib)
    r.dispatch("用工作流「搜」做一遍", "搜", {"词": "天气"})
    st = wait_end(r)
    told = next(x for x in asked[0]["done"] if "先对照用户要的看画面" in x)
    assert "系统安全验证" in told and "换个网站" in told and "takeover" in told and "不要去填" not in told
    assert st["status"] == "done" and st["note"] == "在另一个网站找到 2 条：甲、乙"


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
    assert [o["n"] for o in st["ops"]] == [1, 2, 3] and "t" not in st["ops"][0] and st["ops"][0]["age"] >= 0


def test_a_task_that_needed_looking_at_the_picture_is_not_saved_as_a_workflow():
    lib = FakeLibrary()
    r, _, _, _ = agent_runner([D("create_workflow", name="验证", inputs={}), D("open", target="y"), D("click", target="e1"),
                                   D("click_look", look="有汽车的格子"), D("save_workflow"), D("finish", result="过了")],
                                  None, lib)
    r._click_look = lambda run, d, driver, screen, areas=None: "点了「有汽车的格子」"
    r.start("把验证做完")
    st = wait_end(r)
    assert lib.saved is None  # 每次的图都不一样：存下来回放不了
    assert "这次有回放不了的动作（当场看画面、描线），不存工作流" in names(st)


def test_acting_without_a_workflow_starts_one():
    import threading
    from types import SimpleNamespace

    from cyber_worker.automation.agent.context import TaskState
    from cyber_worker.automation.agent.loop import auto_workflow

    run = SimpleNamespace(objective="给张三发早上好", text="给张三发早上好", one_off=False)
    st = TaskState({}, threading.Event(), [])
    assert auto_workflow("click", st, run) and st.building == "给张三发早上好"
    assert not auto_workflow("click", st, run)  # 已经在记了
    replayed = TaskState({}, threading.Event(), ["回放工作流「发消息」（人名=张三）：做完了"])
    assert not auto_workflow("click", replayed, run) and replayed.building is None
    web = TaskState({}, threading.Event(), ["打开 https://example.com"])
    assert not auto_workflow("click", web, run)
    assert not auto_workflow("open", TaskState({}, threading.Event(), []), run)
    post = SimpleNamespace(objective="发朋友圈", text="发朋友圈，正文：今天去爬山了", one_off=True)
    assert not auto_workflow("click", TaskState({}, threading.Event(), []), post)  # 发帖、朋友圈：一次性的，不记


def test_typed_content_from_the_users_words_is_not_saved():
    from cyber_worker.automation.agent.base import Recorded
    from cyber_worker.automation.agent.recording import Recording

    shot = np.zeros((10, 10, 3), np.uint8)
    rec = Recording()
    rec.steps = [Recorded("点「朋友圈」", shot, (0, 0, 5, 5), shot[:5, :5]),
                 Recorded("输入 朋友圈", shot, text="朋友圈"),
                 Recorded("输入 今天 去爬山了", shot, text="今天 去爬山了"),
                 Recorded("点「发表」", shot, (0, 0, 5, 5), shot[:5, :5])]
    said = "发朋友圈，正文：今天去爬山了"
    assert [s.label for s in rec.fixed({}, said=said)] == ["点「朋友圈」", "输入 朋友圈"]
    rec.steps[2] = Recorded("输入 {正文}", shot, text="{正文}")  # 写成变量的照存
    assert len(rec.fixed({"正文": "今天去爬山了"}, said=said)) == 4


def test_giving_up_right_after_the_user_picked_the_recommended_way_is_sent_back_once():
    import threading

    from cyber_worker.automation.agent.context import TaskState

    st = TaskState({}, threading.Event(), [])
    assert st.ignored_pick(0) == ""  # 没问过
    st.pick = ("搬过来", 2)
    assert "搬过来" in st.ignored_pick(2)
    assert st.ignored_pick(2) == ""  # 只退一次
    st2 = TaskState({}, threading.Event(), [])
    st2.pick = ("搬过来", 2)
    assert st2.ignored_pick(3) == ""  # 照着做过了


def test_the_answer_does_not_wait_for_the_workflow_to_be_saved():
    """办没办成、哪几步值得存都要问模型：先交差，存好了再把编号补上。"""
    import threading
    lib, answered = FakeLibrary(), threading.Event()
    r = tidied_runner(lib, lambda *_: [1] if answered.wait(5) else [])
    r.start("写")
    st = wait_end(r)
    assert st["status"] == "done" and st["note"] == "好" and not st["workflow_id"] and lib.saved is None
    answered.set()
    assert soon(lambda: lib.saved) and soon(lambda: r.state()["workflow_id"])
    kept = [e["run"] for e in r.transcript() if e.get("run")]
    assert kept[-1]["workflow_id"] == r.state()["workflow_id"]


def test_a_task_that_was_not_done_leaves_no_workflow():
    lib, asked = FakeLibrary(), []
    r = tidied_runner(lib, lambda *_: asked.append("整理") or [1])
    r._judge = lambda goal, answer: asked.append("判断") or "not_possible"
    r.start("写")
    wait_end(r)
    assert soon(lambda: asked) and not soon(lambda: lib.saved, 0.3) and "整理" not in asked
