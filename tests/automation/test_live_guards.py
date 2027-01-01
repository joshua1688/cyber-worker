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

from cyber_worker.automation import live as live_module
from cyber_worker.automation.live import (
    expected,
    same_number,
    typed_stale,
    typed_unseen,
    unseen_numbers,
)
from cyber_worker.engine import planner
from cyber_worker.engine.cite import Sources
from cyber_worker.engine.voice.figures import derived, gaps, percents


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


def test_the_draft_that_was_sent_back_is_given_to_the_planner_for_edits():
    r, _, _, asked = agent_runner([D("finish", result="结果是 999"), D("finish", result="我确认不了")])
    r.start("算一下")
    wait_end(r)
    assert asked[0]["draft"] == "" and asked[1]["draft"] == "结果是 999"
    assert "edits" in asked[1]["done"][-1]


def test_number_that_was_read_passes():
    assert unseen_numbers("等于 96，一共 1,200", ["显示：96", "1200 件"]) == []
    assert unseen_numbers("等于 96", ["显示：95"]) == ["96"]
    # 按万、亿约过的数认原数；对不上的照样提醒
    assert unseen_numbers("热度 54.6 万，还有 22.7万", ["546527", "227,751"]) == []
    assert unseen_numbers("热度 13.6 万", ["141391"]) == ["13.6"] and unseen_numbers("54.6 分", ["546527"]) == ["54.6"]


def test_a_send_waits_when_the_user_just_said_something():
    driver = FakeDriver(page=(("e1", "输入框："), ("e2", "发表")))
    batch = D("steps", list=[{"tool": "click", "args": {"target": "e1"}}, {"tool": "type", "args": {"text": "今天天气真好"}},
                             {"tool": "click", "args": {"target": "e2"}}])
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="朋友圈", inputs={}), batch, D("finish", result="好")],
                                  driver)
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
    plan = [D("create_workflow", name="x", app="便签", inputs={}), made_up, right, D("finish", result="写好了")]
    r, _, _, asked = agent_runner(plan, driver)
    r.start("把单号写进便签")
    wait_end(r)
    typed = "".join(c[1] for c in driver.calls if c[0] == "type")
    assert "SO-2024" not in typed and "SF778899" in typed
    assert any("2024" in x and "没有" in x for x in asked[2]["done"])


def test_a_year_filled_in_from_today_is_not_made_up():
    from datetime import date
    year = date.today().year + 1
    said = ["从 1 月 5 日开始"]
    assert typed_unseen({"tool": "type", "args": {"text": f"{year}-01-05"}}, {}, said) == []
    assert typed_unseen({"tool": "type", "args": {"text": "2019-01-05"}}, {}, said) == ["2019"]
    assert typed_unseen({"tool": "type", "args": {"text": f"{year}"}}, {}, said) == [str(year)]  # 不是日期里的照查


def test_typed_unseen_fills_in_variables():
    assert typed_unseen({"tool": "type", "args": {"text": "{单号}"}}, {"单号": "123456"}, ["随便"]) == ["123456"]
    assert typed_unseen({"tool": "type", "args": {"text": "{单号}"}}, {"单号": "123456"}, ["单号 123456"]) == []
    assert typed_unseen({"tool": "type", "args": {"text": "2027-01-09"}}, {}, ["2027 年 1 月 9 日入住"]) == []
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
    r, _, _, _ = agent_runner([D("create_workflow", name="x", app="朋友圈", inputs={}), old, new, D("finish", result="发了")],
                              driver)
    opened = driver.open
    driver.open = lambda target: (opened(target), r._inbox.put("等一下，改成：今天下雨了"))  # 打开以后用户插话
    r.start("发一条：今天天气真好")
    wait_end(r)
    typed = "".join(c[1] for c in driver.calls if c[0] == "type")
    assert typed == "今天下雨了" and driver.calls.count(("click", "e2")) == 1


def test_revisits_flag_a_position_seen_a_third_time_but_not_counters():
    from cyber_worker.automation.live import Revisits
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

    from cyber_worker.automation.live import Revisits
    r = Revisits()
    words = ["请点击所有包含 钟 的图片", "验证"]
    rng = np.random.default_rng(1)
    pics = [np.kron(rng.integers(0, 255, (5, 8, 3), dtype=np.uint8), np.ones((40, 40, 1), np.uint8)) for _ in range(4)]
    assert all(r.after(words, None, p) == "" for p in pics)
    same = pics[0]
    assert r.after(words, None, same) == ""  # 第二次
    assert "出现过 2 次" in r.after(words, None, same)


def test_retro_keeps_each_thought_next_to_what_happened():
    from cyber_worker.automation.live import Run, retro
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
    from cyber_worker.automation.live import left_on_screen
    hud = ["6×6 数独：每行、每列、每个宫里 1-6 各出现一次。还空着 10 格。先点一个空格"]
    assert left_on_screen("数独填完了，全部正确。", hud) == "还空着 10 格"
    assert left_on_screen("拼好了", ["剩余：3"]) == "剩余：3"
    assert left_on_screen("删了 3 条", ["您本月流量已用 80%，剩余4.2GB", "剩余 30 天"]) == ""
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
    r, _, _, _ = agent_runner([D("create_workflow", name="x", app="记事本", inputs={}), D("click", target="e1"),
                               D("finish", result="好")])
    r._record = kept.append
    r.start("写")
    wait_end(r)
    asks = kept[0]["asks"]
    assert kept[0]["status"] == "done" and [a["tool"] for a in asks] == ["create_workflow", "click", "finish"]
    assert all({"at", "read", "think", "act"} <= set(a) for a in asks) and any("点击" in x for x in asks[1]["did"])


def test_a_long_task_goes_on_while_it_keeps_seeing_new_things():
    """步数上限只拦「在耗」的：一直有新东西（新的字）就接着做，不会走到 60 步被一刀切。"""
    driver = FakeDriver()
    driver.click = lambda ref: driver.page.append((f"n{len(driver.page)}", f"新内容{len(driver.page)}"))
    targets = ["e1", *[f"n{i}" for i in range(2, 76)]]  # 每次点刚出来的那个：不是原地重复
    answers = [D("create_workflow", name="x", app="长任务", inputs={}), *[D("click", target=t) for t in targets],
               D("finish", result="做完了")]
    r, _, _, asked = agent_runner(answers, driver)
    r.start("做一件很长的事")
    assert wait_end(r)["status"] == "done" and len(asked) == 77


def test_writing_a_long_story_about_a_programmer_is_not_a_task():
    from cyber_worker.automation.live import tasky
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
    from cyber_worker.automation.live import Stuck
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
    from cyber_worker.automation.live import Stuck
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
    lib.ops, lib.back = ("验证",), {"验证": ("x/workflows/验证.yaml", "记事本")}
    lib.replay = lambda workflow_id, variables, io, gate, task="": ("failed", "s01 没找到要点的目标")
    r, _, _, asked = agent_runner([D("reuse_workflow", workflow="验证", inputs={}), D("finish", result="通过了"),
                                   D("fail", reason="没做成")], driver, lib)
    r.start("把验证做完")
    st = wait_end(r)
    assert any("动手的每一步都没成功" in x for x in asked[-1]["done"])  # 画面上的「通过」可能是上次留下的
    assert st["status"] != "done"


def test_zoom_count_restarts_after_progress():
    """放大看的次数只数上次有进展以来的：动手起了作用就重新数，动手没起作用照旧往上数。"""
    from cyber_worker.automation.agent.guards.chain import Guards
    from cyber_worker.engine.planner import Decision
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
    from cyber_worker.automation.agent.guards.finish import borrowed_you
    assert borrowed_you("IQ 测试做完了，你的分数是 145", ["Your IQ score: 145"]) == "你的分数是"
    assert borrowed_you("做完了，你的 IQ 是 97", ["Your IQ is 97"]) == "你的 IQ"
    assert borrowed_you("交卷了，页面显示「谢谢，已收到你的答卷」", ["谢谢，已收到你的答卷"]) == ""
    assert borrowed_you("我做完了，得分 145", ["Your IQ score: 145"]) == ""
    assert borrowed_you("你的待办有 3 条", ["待办", "买菜"]) == ""  # 画面上没有对操作的人说话：不管
    driver = FakeDriver(page=(("e1", "Your IQ score: 145"),))
    r, _, _, asked = agent_runner([D("open", target="测试"), D("finish", result="你的分数是 145"),
                                   D("finish", result="我做完了，得分 145")], driver)
    r.start("做一下这个测试")
    st = wait_end(r)
    assert "照搬了画面上的话" in asked[-1]["done"][-1] and st["note"] == "我做完了，得分 145"


def test_you_in_a_file_is_not_the_screen_talking_to_the_operator():
    """视频文字稿、文件里的人说「你的」，不是画面对操作的人说的话：回答里写「你的焦虑」不退回。"""
    r, _, _, asked = agent_runner([D("read_file", path="/x/transcript.md"), D("finish", result="你的焦虑来自比较")])
    text = planner.as_data("你的焦虑不是它造成的")
    r._read_local = lambda run, d: f"读了「/x/transcript.md」第 1–1 行（共 1 行）：\n{text}"
    r.start("看看这份文字稿讲了什么")
    assert wait_end(r)["note"] == "你的焦虑来自比较" and len(asked) == 2


def test_attempts_go_back_to_one_as_soon_as_the_act_made_progress():
    """第 7 关第 2 次尝试过了，看到第 8 关时卡片就该回到 1，不等下一下动手。"""
    from cyber_worker.automation.agent.guards.chain import Guards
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

    from cyber_worker.automation.agent.context import TaskState
    from cyber_worker.automation.agent.guards.finish import HANDED_OVER, before_finish
    run = SimpleNamespace(text="开一局斗地主", steps=[], task=True, cards=[], found=None, sources=Sources())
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
        r.growth = lambda work, text, run, got=got: got.append(text) or {"points": 10}
        r.start("打开那个网站看标题")
        assert wait_end(r)["status"] == "done"
        for _ in range(50):
            if got:
                break
            time.sleep(0.02)
        assert bool(got) == earns, verdict


def test_xp_comes_after_the_task_is_shown_done_and_uses_the_quick_judge():
    """给修为用不深度思考的判定；页面先画出「做完」那一行，经验珠才有地方飞。"""
    r, _, _, _ = agent_runner([D("click", target="e1"), D("finish", result="点好了")], FakeDriver(page=(("e1", "按钮"),)))
    asked, got = [], []
    r._judge = lambda goal, answer: asked.append("slow") or "done"
    r.quick_judge = lambda goal, answer: asked.append("quick") or "done"
    r.growth = lambda work, text, run: got.append((run, r.run_status(run)["status"])) or {"points": 10}
    r.start("点一下按钮")
    run = wait_end(r)
    for _ in range(50):
        if got:
            break
        time.sleep(0.02)
    assert asked == ["quick"] and got == [(run["id"], "done")]


def test_the_outcome_judge_is_told_what_was_shown_on_cards():
    """清单放在卡片里、回答只说「抓了 2 条」：判定要看得到卡片，不然会当成没给。"""
    card = {"kind": "list", "title": "视频清单", "rows": [{"text": "杭州"}, {"text": "巴西"}]}
    r, _, _, _ = agent_runner([D("click", target="e1"), D("show", **card), D("finish", result="抓了 2 条")],
                              FakeDriver(page=(("e1", "按钮"),)))
    told = []
    r._judge = r.quick_judge = lambda goal, answer: told.append(answer) or "done"
    r.growth = lambda work, text, run: {"points": 10}
    r.start("把这个主页的视频列成清单")
    wait_end(r)
    for _ in range(50):
        if told:
            break
        time.sleep(0.02)
    assert told and all("抓了 2 条" in x and "杭州、巴西" in x for x in told), told


def test_repeated_answer_spots_copied_old_answer():
    from cyber_worker.automation.agent.guards.finish import repeated_answer
    old = "前30条主要是：讨论Matt和土豆姐的Skill仓库实用性（哪些skill真有用、哪些是摆设）、强模型vs弱模型跑skill的差异。"
    assert repeated_answer(old, ["随便聊聊", old + "\n（给用户看了一张卡片「评论区」：30 条）"])
    assert not repeated_answer("前30条里大家主要在问程序员会不会失业，还有几个人在找视频里提到的仓库地址和下载方法。", [old])
    assert not repeated_answer("好了", ["好了"])


def test_a_login_wall_seen_on_screen_is_asked_about_before_finishing():
    """画面上写着「登录后查看更多」，回答说要登录却没问过用户：退回去先问；问过了就放行。"""
    from types import SimpleNamespace

    from cyber_worker.automation.agent.context import TaskState
    from cyber_worker.automation.agent.guards.finish import before_finish
    run = SimpleNamespace(text="读 30 条评论", steps=[], task=True, cards=[], found=None, sources=Sources(), talk=[])
    rt = SimpleNamespace(keep_display=False, _history=[], _video_facts=lambda: [])

    def check(answer, talk=()):
        run.talk = list(talk)
        st = TaskState(held={}, stop=None, done=["读到 9 条"], driver=SimpleNamespace(borrowed=lambda: []))
        return before_finish(rt, SimpleNamespace(run=run, task=st, seen=[(1, "登录后查看更多评论")], args={}), "", answer)

    assert "ask_user" in (check("不登录只能看到前 9 条，你说一声我就去登") or "")
    assert check("不登录只能看到前 9 条", [{"q": "要登录才能看全，怎么登？"}]) is None
    assert check("读到 9 条评论") is None


def test_swiping_counts_as_having_worked_on_the_screen():
    """只划动过的任务没有能存进工作流的步骤，但确实操作过：交差不退回。"""
    from types import SimpleNamespace as NS

    from cyber_worker.automation.agent.guards.finish import _worked_on_screen
    ask = {"tool": "swipe", "args": {"direction": "up"}, "steps": ["往上划"]}
    assert _worked_on_screen(NS(asks=[ask]))
    assert not _worked_on_screen(NS(asks=[{**ask, "idle": 1}, {"tool": "open", "args": {"target": "计算器"}}]))


def test_image_comparison_and_picture_reading_do_not_share_a_name():
    r, *_ = agent_runner([D("finish", result="好")])
    r.see = lambda data, ask: "看到了"
    assert r._image_embedder() is None
    r.make_image_embedder, r.models = (lambda: "向量模型"), type("M", (), {"missing": lambda self, x: ()})()
    assert r._image_embedder() == "向量模型" and r.see(b"", "") == "看到了"


def test_waiting_on_a_screen_that_never_changes_is_stopped():
    """画面一点没变，等过两次就不再等；进度在走、看过一眼、说好等到几点的照旧。"""
    from cyber_worker.automation.agent.guards.chain import Guards
    from cyber_worker.engine.planner import Decision

    def waits(screens, args=None, between=""):
        g, held = Guards(3), []
        for text in screens:
            seen = (("e1", text),)
            g.after_look([], seen, None, "")
            held.append(bool(g.before_act(Decision("", "wait", args or {"seconds": 5}), [], False, seen)[1]))
            if between:
                g.before_act(Decision("", between, {}), [], False, seen)
        return held

    assert waits(["完成（灰的，点不了）"] * 4, {"seconds": 8}) == [False, False, True, True]
    assert waits(["加载中"] * 5, {"seconds": 3}) == [False] * 5  # 短等几次：可能只是加载慢
    assert waits(["加载中"] * 6, {"seconds": 3})[5]  # 加起来也久了
    assert waits([f"正在上传 {n}%" for n in (10, 20, 30, 40)]) == [False] * 4
    assert waits(["09:58"] * 4, {"until": "10:00"}) == [False] * 4
    assert waits(["加载中"] * 4, between="zoom") == [False] * 4


def test_a_window_that_is_gone_is_told_to_the_model_instead_of_ending_the_task():
    """正在用的窗口没了：模型收到这句话、去问用户；不直接失败，也不把写给模型看的话甩给用户。"""
    from cyber_worker.automation.agent.base import WindowGone

    class Closing(FakeDriver):
        def elements(self):
            if any(c[0] == "click" for c in self.calls):
                raise WindowGone("借来的窗口不在了")
            return super().elements()

    r, _, _, asked = agent_runner([D("open", target="计算器"), D("create_workflow", name="看记录", description="看记录"),
                                   D("click", target="e1"), D("ask_user", question="窗口关掉了，要不要重新打开？")],
                                  driver=Closing())
    r.say("打开计算器看看记录")
    assert wait_end(r)["status"] == "waiting"
    assert any("借来的窗口不在了" in line for line in asked[-1]["done"]) and asked[-1]["screen"] == ()


def test_a_long_job_is_reminded_to_hand_in_what_it_has():
    from cyber_worker.automation.agent.guards.chain import Guards
    g = Guards(3)
    ask = {"tool": "web_search", "read": 0, "think": 100, "act": 100}
    assert g.overtime([ask] * 2) == "" and "10 分钟" in g.overtime([ask] * 3)
    assert g.overtime([ask] * 4) == "" and g.overtime([ask] * 5)  # 过一阵再提醒
    assert Guards(3).overtime([{**ask, "tool": "ask_user"}] * 9) == ""  # 等用户的时间不算


def test_a_page_scrolled_from_top_to_bottom_counts_as_read_through():
    from cyber_worker.engine.planner.tools.control import scrolled_through
    top, end = "打开 http://a.com/x", "滚动 down（滚到了：已经到底，下面没有了）"
    assert scrolled_through([top, "滚动 down（滚到了：在 40% 处，上面下面都还有）", end])
    assert not scrolled_through([top, "滚动 down（滚到了：在 40% 处，上面下面都还有）"])
    assert not scrolled_through([top, "点击 e3（下一页）", end]) and not scrolled_through([end])


def test_a_trailing_zero_is_the_same_number():
    assert unseen_numbers("合计 466.30 元", ["算：39.50 + 62.00 = 466.3"]) == []
    assert unseen_numbers("合计 466.35 元", ["算：39.50 + 62.00 = 466.3"]) == ["466.35"]
    assert unseen_numbers("人情 24,685 元，占 36.6%", ["合计 24684.9，36.57%"]) == []  # 四舍五入过的
    assert unseen_numbers("7、8 月都在 2,600 以上，平时 1,500–3,100 之间", ["2603.56 2638.4 1529.97 3090.15"]) == []  # 概数
    assert unseen_numbers("7 月 2,600 元", ["2503.56"]) == ["2,600"]
    assert unseen_numbers("人情 24,690 元", ["合计 24684.9"]) == ["24,690"] and unseen_numbers("96 件", ["95.7"]) == ["96"]


def test_the_gap_between_two_numbers_read_is_not_made_up():
    assert gaps("F114 ¥2718，比 F131（¥3047）省 329", ["329"]) == {"329"}
    assert gaps("F114 ¥2718，省 330", ["330"]) == set()


def test_numbers_worked_out_from_a_short_document_are_not_made_up():
    read = ["月租金 3800 元，押二付三", "每日按欠付金额的 0.05% 支付", "每日按欠付金额的 0.5% 支付", "支付 2 个月租金"]
    assert derived(["1.9", "19", "7600", "4321", "13800001234"], read) == {"1.9", "19", "7600"}
    assert derived(["7600"], [*read, " ".join(str(n) for n in range(100, 200))]) == set()  # 一大堆数：什么都凑得出


def test_dates_and_versions_are_not_taken_for_amounts():
    said = "租期到 2028.1.9，旧版 4200，新版 4100"
    assert gaps(said, ["2028.1.9", "100"]) == {"100"}
    assert derived(["2028.1.9", "8300"], ["4200", "4100"]) == {"8300"}


def test_a_check_that_crashes_does_not_lose_the_answer(monkeypatch):
    """核对的程序自己出错：写好的回答照样交，写明没核对完。"""
    from cyber_worker.automation.agent.tools import control

    def broken(*_):
        raise ValueError("算不了")

    monkeypatch.setattr(control, "before_finish", broken)
    r, _, _, _ = agent_runner(_built(D("click", target="e1"), D("finish", result="一共改了 5 处")))
    r.start("试试")
    st = wait_end(r)
    assert st["status"] == "done" and st["note"].startswith("一共改了 5 处") and control.UNCHECKED in st["note"]


def test_a_percentage_worked_out_from_its_own_row_is_not_made_up():
    table = "| 201 | 69 | 124 | +79.7% |\n| 102 | 145 | 210 | 44.8% |\n| 604 | 131 | 117 | -10.7% |"
    assert percents(table, ["79.7", "44.8", "10.7"]) == {"79.7", "44.8", "10.7"}
    assert percents("| 201 | 69 | 124 | +97.7% |", ["97.7"]) == set()  # 算错的
    assert percents("201 这户 69\n本月 124，涨 79.7%", ["79.7"]) == set()  # 不在同一行，看不出是拿谁算的


def test_the_same_answer_is_fine_when_this_run_really_read_it():
    from cyber_worker.automation.agent.guards.finish import grounded
    answer = "报名成功，编号 V-3108。填的是林小满、周六下午，简历用的「简历-林小满-最新.pdf」，还有一寸照"
    read = ["输入 林小满", "选了「周六下午」", "选好了文件「简历-林小满-最新.pdf」", "选好了文件「一寸照.jpg」",
            "报名成功", "编号 V-3108"]
    assert grounded(answer, read)
    assert not grounded(answer, ["报名成功", "编号 V-4000", "林小满"])  # 编号对不上：是抄的
    assert not grounded("大家都说好看，还有人问链接、问尺码、问能不能便宜一点", ["评论区", "发货太慢了", "客服不理人"])
