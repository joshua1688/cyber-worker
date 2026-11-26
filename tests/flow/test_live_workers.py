"""Several helpers, the coordinator, chat, games and the conversation."""

from __future__ import annotations

import sys
import threading
import time

import numpy as np
import pytest
from live_fakes import (
    D,
    FakeDisplay,
    FakeDriver,
    FakeLibrary,
    FakeTarget,
    G,
    _built,
    _parallel_runner,
    _release,
    _typed,
    _until,
    _video_runner,
    agent_runner,
    runner,
    slow_game,
    wait_end,
)

from cyber_worker.flow import live as live_module
from cyber_worker.flow.live import (
    BackgroundIO,
    LiveError,
    LiveRunner,
)


def test_replay_failure_says_so():
    t, lib = FakeTarget(), FakeLibrary(existing="x")
    lib.result = ("failed", "目标没找到")
    r, _ = runner(t, lib)
    r.start("1+1")
    st = wait_end(r)
    assert st["status"] == "failed" and "目标没找到" in st["error"]


def test_replay_tells_the_page_each_typed_char():
    """页面靠 typed 变长放键盘声、画标签：回放时要一个字一个字地告诉它，且字真的打出去了才算。"""
    r, _ = runner(FakeTarget(shown="2"), FakeLibrary(existing="calculator/flows/x.yaml"))
    r.start("算一下 1+1")
    assert _typed(wait_end(r)) == ["1+1"]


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


def test_display_only_counts_as_live_once_it_is_really_open():
    r, _, _, _ = agent_runner([D("finish", result="你好")])
    r.start("你好")
    st = wait_end(r)
    assert st["live"] is False  # 只是聊天：不开虚拟屏

    r, _, _, _ = agent_runner([D("open", target="计算器"), D("finish", result="好了")])
    r.start("打开计算器")
    assert wait_end(r)["live"] is True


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


def test_a_note_stays_for_the_next_questions():
    driver = FakeDriver()
    noted = D("click", target="e1")
    noted.note = "第一页：大胡要退款"
    r, _, _, asked = agent_runner([D("create_flow", name="x", app="记事本", inputs={}), noted, D("finish", result="好")], driver)
    r.start("看评论")
    wait_end(r)
    assert any("记下：第一页：大胡要退款" in str(q) for q in asked)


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


def test_finish_saves_the_flow_without_another_question():
    lib, driver = FakeLibrary(), FakeDriver()
    answers = [D("create_flow", name="写", app="记事本", inputs={}), D("click", target="e1"), D("finish", result="好")]
    r, _, _, _ = agent_runner(answers, driver, lib)
    r.start("写")
    wait_end(r)
    assert lib.saved and lib.saved[0] == "写"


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


def test_a_delete_confirmation_is_never_learned_as_a_habit():
    from cyber_worker.flow.live import Run
    r = LiveRunner(None)
    run = Run("r1", "把视频删了")
    confirm = [{"title": "删除", "detail": "", "danger": True}, {"title": "算了", "detail": "留着"}]
    assert r._picked(run, "确认删掉吗？", confirm, "2", "删除前确认") == "2（选的是：算了）"
    assert run.picks == []  # 每次都要你亲口定：不学「删除前确认时你要算了」
    r._picked(run, "要哪种？", [{"title": "视频分析"}, {"title": "只下载"}], "1", "只发来一个链接")
    assert run.picks == [("只发来一个链接", "视频分析", "1")]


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


def test_a_message_that_flashes_and_vanishes_is_still_reported_with_its_colour():
    from types import SimpleNamespace as NS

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


def test_a_hand_back_that_arrives_after_the_task_ended_is_not_a_new_task():
    from cyber_worker.flow.live import HANDED_BACK
    r = LiveRunner(None)
    spawned = []
    r._spawn = lambda text, persona: spawned.append(text)
    r._inbox.put(HANDED_BACK)
    r._inbox.put(HANDED_BACK)
    r._next(False)
    assert spawned == []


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


def test_card_progress_and_estimate_helpers():
    assert live_module.card_progress("已读 3 条", done=1, total=4, eta=90, side="找到 2 条") == {
        "main": "已读 3 条", "pct": 25, "eta": "还要 2 分钟", "side": "找到 2 条"}
    assert live_module.estimate(1, 100, since=0.0, now=10.0) is None  # 才做 1%：不估
    assert live_module.estimate(10, 100, since=0.0, now=10.0) == pytest.approx(90.0)
    assert live_module.step_progress({"pct": 40, "text": "24 / 53 MB · 还要 12 秒"}) == {
        "main": "24 / 53 MB", "pct": 40, "eta": "还要 12 秒", "side": ""}
    assert live_module.fallback_objective("看看 www.example.com 这个  页面里写了什么东西呢这个页面里写了什么东西呢呢呢") \
        == "看看 这个 页面里写了什么东西呢这个页面里写了什么东西…"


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
