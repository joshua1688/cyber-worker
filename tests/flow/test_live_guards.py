"""Checks before finishing and while working: nudges, attempts, mismatches, numbers, stale notes."""

from __future__ import annotations

import time

from live_fakes import (
    D,
    FakeDriver,
    FakeLibrary,
    G,
    _built,
    _Settings,
    agent_runner,
    wait_end,
)

from cyber_worker.flow import live as live_module
from cyber_worker.flow.live import (
    expected,
    same_number,
    typed_stale,
    typed_unseen,
    unseen_numbers,
)


def test_result_compares_as_numbers():
    assert same_number("2", expected("1", "+", "1"))
    assert same_number("0.333333333", expected("1", "÷", "3"))
    assert not same_number("3", expected("1", "+", "1"))
    assert not same_number("错误", expected("1", "÷", "0"))


def test_same_answer_gets_a_nudge_then_a_stop():
    r, driver, _, asked = agent_runner([D("open", target="计算器"), *[D("click", target="e1")] * 12])
    r.start("做点事")
    st = wait_end(r)
    assert st["status"] == "failed" and "没有进展" in st["error"]
    assert driver.closed and driver.calls.count(("click", "e1")) == 8  # 第 9 次才叫停
    assert any("提醒" in x for x in asked[-1]["done"])  # 先提醒过


def test_answer_with_a_number_never_read_goes_back_once():
    r, _, _, asked = agent_runner([D("finish", result="结果是 999"), D("finish", result="我确认不了")])
    r.start("算一下")
    st = wait_end(r)
    assert st["note"] == "我确认不了" and "999" in asked[1]["done"][-1]


def test_number_that_was_read_passes():
    assert unseen_numbers("等于 96，一共 1,200", ["显示：96", "1200 件"]) == []
    assert unseen_numbers("等于 96", ["显示：95"]) == ["96"]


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


def test_finish_with_nothing_operated_is_sent_back_once():
    """计算器开着上次的结果：什么都没按就拿它回答，换个算式就错了。"""
    r, _, _, asked = agent_runner(_built(D("finish", result="96"), D("finish", result="打开了")))
    r.start("试试")
    st = wait_end(r)
    assert any("还没有操作过" in x for x in asked[-1]["done"])
    assert st["status"] == "done" and st["note"] == "打开了"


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


def test_revisits_flag_a_position_seen_a_third_time_but_not_counters():
    from cyber_worker.flow.live import Revisits
    r = Revisits()
    a = ["已移动 1 次", "3行2列 6", "3行3列 空"]
    b = ["已移动 2 次", "3行2列 空", "3行3列 6"]
    assert r.after(a) == "" and r.after(b) == ""
    assert r.after(["已移动 3 次", *a[1:]]) == ""  # 第二次：还可能是正常的回头
    assert "出现过 2 次" in r.after(["已移动 5 次", *a[1:]])
    maze = ["面朝东。前方：通路  左边：墙  右边：墙"]  # 迷宫里一样的走廊到处都是：按位置分
    assert all(r.after(maze, ((x, 0), 1)) == "" for x in range(5))
    assert r.after([]) == ""


def test_revisits_with_a_picture_do_not_count_the_same_words_over_new_pictures():
    """字一样、图换了新的（点过的格子换图）：不算回到老样子；样子也一样才算。"""
    import numpy as np

    from cyber_worker.flow.live import Revisits
    r = Revisits()
    words = ["请点击所有包含 钟 的图片", "验证"]
    rng = np.random.default_rng(1)
    pics = [np.kron(rng.integers(0, 255, (5, 8, 3), dtype=np.uint8), np.ones((40, 40, 1), np.uint8)) for _ in range(4)]
    assert all(r.after(words, None, p) == "" for p in pics)
    same = pics[0]
    assert r.after(words, None, same) == ""  # 第二次
    assert "出现过 2 次" in r.after(words, None, same)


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
    # 游戏顶上的命、机会是剩下的本钱，不是没做完的活
    assert left_on_screen("一共 39 块砖", ["打掉 1 块 还剩 3 条命 最高 0 第 1 局"]) == ""
    assert left_on_screen("好了", ["还有 2 次机会", "剩余 3 条命"]) == ""
    assert left_on_screen("好了", ["还剩 3 条命，还剩 4 块"]) == "还剩 4 块"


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


def test_writing_a_long_story_about_a_programmer_is_not_a_task():
    from cyber_worker.flow.live import tasky
    assert not tasky("给我写一篇1500字的小故事，讲一只猫当程序员")   # 写作：先走闲聊短路
    assert not tasky("程序员是做什么的")
    assert tasky("把 https://example.com/a 的内容写成1500字的文章") is False  # 要长文：短路先看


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


def test_clipboard_is_put_back_when_the_task_ends():
    board = ["用户原来复制的"]
    driver = FakeDriver(page=(("e1", "输入框"),))
    r, driver, _, _ = agent_runner(_built(D("write_clipboard", text="一大段要粘贴的字")), driver)
    r.clipboard = (lambda: board[0], lambda t: board.__setitem__(0, t))
    r.start("试试")
    wait_end(r)
    assert board[0] == "用户原来复制的"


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


def test_looking_in_between_does_not_reset_the_attempt_count():
    """拖了没过 → 放大看一眼 → 再拖没过：看一眼不算进展，「第 N 次尝试」接着往上数；真有进展才回到 1。"""
    from cyber_worker.flow.live import Stuck
    s = Stuck(tries=99)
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
    from cyber_worker.flow.live import Stuck
    s = Stuck(tries=99)
    for done in ("", "拖了 300, 0 点", "拖了 300, 0 点"):
        s.after("drag_look", "same", done)
    assert s.attempt == 3
    s.after("zoom", "look", "拖了 300, 0 点")
    s.after("drag_look", "same", "放大看「缺口」，看到：在右边")
    assert s.attempt == 4


def test_a_new_way_after_no_effect_is_the_next_attempt_and_progress_resets_it():
    """闯关第 4、5 关那样：拖了没跟着动 → 换个说法再拖 = 第 2 次；进下一关一次点三个没点上 → 原样再点不算 →
    改成一个一个点 = 第 2 次；点上了就回到 1。只看的步骤不打断。"""
    a, done = live_module.Attempts(), []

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


def test_a_result_that_differs_from_what_was_expected_is_a_mismatch():
    """工具报的没起作用、页面冒出来的报错都算和预想不一样；只是新出现了普通的字不算。"""
    for said in ("点击 e3（画面没有变化）", "拖完又弹回原处", "（一闪就没了：「验证失败，请重试」）", "（新出现：密码不正确）",
                 "「滑块」只能往右挪，认出的「缺口」却在另一边"):
        assert live_module.NO_EFFECT.search(said), said
    assert not live_module.NO_EFFECT.search("点击 e3（新出现：验证通过）")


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


def test_zoom_count_restarts_after_progress():
    """放大看的次数只数上次有进展以来的：动手起了作用就重新数，动手没起作用照旧往上数。"""
    from cyber_worker.engine.planner import Decision
    from cyber_worker.flow.agent.guards.chain import Guards
    g, done = Guards(3), []

    def step(tool, result):
        g.after_look(done, (), None, "")
        g.before_act(Decision("", tool, {}), done, False, ())
        done.append(result)

    step("zoom", "放大看「题目」，看到：…")
    step("stroke", "沿着线描（没画上：笔走过的地方没有变化）")
    step("zoom", "放大看「题目」，看到：…")
    assert g.zooms == 2
    step("click", "点击 e3（新出现：第 8 / 23 关）")
    step("zoom", "放大看「新的题」，看到：…")
    assert g.zooms == 1


def test_the_zoom_count_reaches_the_planner_even_when_it_is_zero():
    """「上次有进展以来放大看了几次」是 0 也要交给模型那边：不交会被当成没数、按整件事算（IQ 测试第 5 题起放大全被拦）。"""
    r, _, _, asked = agent_runner([D("finish", result="好")])
    r.start("做点事")
    wait_end(r)
    assert asked[0]["zooms"] == 0


def test_a_result_that_copies_the_pages_you_is_sent_back_once_to_say_i():
    """画面上写「Your IQ score: 145」（对操作的人说的），交差写成「你的分数」：退回一次改成「我」；坚持就放行。"""
    from cyber_worker.flow.agent.guards.finish import borrowed_you
    assert borrowed_you("IQ 测试做完了，你的分数是 145", ["Your IQ score: 145"]) == "你的分数是"
    assert borrowed_you("做完了，你的 IQ 是 97", ["Your IQ is 97"]) == "你的 IQ"
    assert borrowed_you("我做完了，得分 145", ["Your IQ score: 145"]) == ""
    assert borrowed_you("你的待办有 3 条", ["待办", "买菜"]) == ""  # 画面上没有对操作的人说话：不管
    driver = FakeDriver(page=(("e1", "Your IQ score: 145"),))
    r, _, _, asked = agent_runner([D("open", target="测试"), D("finish", result="你的分数是 145"),
                                   D("finish", result="我做完了，得分 145")], driver)
    r.start("做一下这个测试")
    st = wait_end(r)
    assert "照搬了画面上的话" in asked[-1]["done"][-1] and st["note"] == "我做完了，得分 145"


def test_attempts_go_back_to_one_as_soon_as_the_act_made_progress():
    """第 7 关第 2 次尝试过了，看到第 8 关时卡片就该回到 1，不等下一下动手。"""
    from cyber_worker.flow.agent.guards.chain import Guards
    g, done = Guards(3), []
    g.attempts.step("drag_look", {"target": "滑块"}, done)
    done.append("按住拖了，但「拼图块」没跟着动")
    assert g.attempts.step("drag_look", {"target": "滑轨上的滑块"}, done) == 2
    done.append("拖了 275, 0 点（新出现：第 8 / 23 关）")
    g.after_look(done, ((1, "第 8 / 23 关"),), None, "拖滑块")
    assert g.attempts.n == 1
    assert g.attempts.step("click_look", {"target": "图片"}, done) == 1


def test_a_borrowed_window_left_in_the_live_window_is_not_handed_over_with_words():
    """借来的窗口留在直播窗里：用户的屏幕上没有它，「你接着玩吧」做不到，退回一次，让它说怎么拿回去。"""
    from types import SimpleNamespace

    from cyber_worker.flow.agent.context import TaskState
    from cyber_worker.flow.agent.guards.finish import HANDED_OVER, before_finish
    run = SimpleNamespace(text="开一局斗地主", steps=[], task=True, cards=[], found=None, sources={})
    st = TaskState(held={}, stop=None, done=[], driver=SimpleNamespace(borrowed=lambda: ["微信"]))
    c = SimpleNamespace(run=run, task=st, seen=[], args={})
    rt = SimpleNamespace(keep_display=True, _history=[], _video_facts=lambda: [])
    assert before_finish(rt, c, "", "开好了，牌发下来了，你接着玩吧") == HANDED_OVER
    assert before_finish(rt, c, "", "开好了，牌发下来了，你接着玩吧") is None  # 坚持就放行
    st2 = TaskState(held={}, stop=None, done=[], driver=SimpleNamespace(borrowed=lambda: ["微信"]))
    assert before_finish(rt, SimpleNamespace(run=run, task=st2, seen=[], args={}),
                         "", "开好了。要自己玩就说「还给我」") is None
    rt.keep_display = False  # 不留虚拟屏：做完窗口就还回去了，用户真能接着玩
    st3 = TaskState(held={}, stop=None, done=[], driver=SimpleNamespace(borrowed=lambda: ["微信"]))
    assert before_finish(rt, SimpleNamespace(run=run, task=st3, seen=[], args={}), "", "你接着玩吧") is None


def test_a_finish_the_judge_calls_not_possible_earns_no_xp():
    """「打不开，没有标题」也是交差：结果判定说办不成，不给修为；办成的照给。"""
    for verdict, earns in (("not_possible", False), ("done", True)):
        driver = FakeDriver(page=(("e1", "按钮"),))
        r, _, _, _ = agent_runner([D("click", target="e1"), D("finish", result="打不开")], driver)
        got = []
        r._judge = lambda goal, answer, v=verdict: v
        r.growth = lambda work, text, got=got: got.append(text) or {"points": 10}
        r.start("打开那个网站看标题")
        assert wait_end(r)["status"] == "done"
        for _ in range(50):
            if got:
                break
            time.sleep(0.02)
        assert bool(got) == earns, verdict


def test_repeated_answer_spots_copied_old_answer():
    from cyber_worker.flow.agent.guards.finish import repeated_answer
    old = "前30条主要是：讨论Matt和土豆姐的Skill仓库实用性（哪些skill真有用、哪些是摆设）、强模型vs弱模型跑skill的差异。"
    assert repeated_answer(old, ["随便聊聊", old + "\n（给用户看了一张卡片「评论区」：30 条）"])
    assert not repeated_answer("前30条里大家主要在问程序员会不会失业，还有几个人在找视频里提到的仓库地址和下载方法。", [old])
    assert not repeated_answer("好了", ["好了"])


def test_a_login_wall_seen_on_screen_is_asked_about_before_finishing():
    """画面上写着「登录后查看更多」，回答说要登录却没问过用户：退回去先问；问过了就放行。"""
    from types import SimpleNamespace

    from cyber_worker.flow.agent.context import TaskState
    from cyber_worker.flow.agent.guards.finish import before_finish
    run = SimpleNamespace(text="读 30 条评论", steps=[], task=True, cards=[], found=None, sources={}, talk=[])
    rt = SimpleNamespace(keep_display=False, _history=[], _video_facts=lambda: [])

    def check(answer, talk=()):
        run.talk = list(talk)
        st = TaskState(held={}, stop=None, done=["读到 9 条"], driver=SimpleNamespace(borrowed=lambda: []))
        return before_finish(rt, SimpleNamespace(run=run, task=st, seen=[(1, "登录后查看更多评论")], args={}), "", answer)

    assert "ask_user" in (check("不登录只能看到前 9 条，你说一声我就去登") or "")
    assert check("不登录只能看到前 9 条", [{"q": "要登录才能看全，怎么登？"}]) is None
    assert check("读到 9 条评论") is None
