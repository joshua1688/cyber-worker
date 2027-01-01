"""回答问题：同一句话到了两遍（两个页面、连点）只算一次。"""
import time

from live_fakes import D, agent_runner, wait_end

from cyber_worker.engine.planner import as_data


def test_the_same_answer_arriving_twice_is_told_once():
    r, *_ = agent_runner([D("ask_user", question="算什么？"), D("open", target="计算器"), D("finish", result="好")])
    r.say("帮我算一下")
    assert wait_end(r)["status"] == "waiting"
    r.say("1 加 1")
    r.say("1 加 1")  # 两个页面、连点：同一句又到了一遍
    end = time.time() + 3
    while r.state()["status"] != "done" and time.time() < end:
        time.sleep(0.01)
    assert r.state()["status"] == "done" and len(r.state()["talk"]) == 1


def test_confirming_a_send_ends_with_our_words_not_a_claim_that_it_was_sent():
    r, _, _, _ = agent_runner([D("app_do", action="review.send", args={"id": 7}),
                               D("finish", result="发好了，私密朋友圈")])

    class Reg:
        def run(self, name, args, said=""):
            return {"say": "第 7 条确认了，还没发出去，马上另开一件事去发，发完了会另外告诉你（给「我」：海边）", "card": None}

        def query(self, what, name=""):
            return ""
    r.actions = Reg()
    r.start("现在发")
    st = wait_end(r)
    assert st["result"] == "交给我去发了，发好了会另外告诉你。"


def test_undo_is_told_by_what_was_really_undone_not_by_the_guess_written_before():
    r, _, _, _ = agent_runner([D("app_do", action="action.undo", args={}, answer="撤了，界面恢复浅色")])

    class Reg:
        def run(self, name, args, said=""):
            return {"say": "撤销了：话量", "card": None}

        def query(self, what, name=""):
            return ""
    r.actions = Reg()
    r.start("撤销刚才那个")
    assert wait_end(r)["result"] == "撤销了：话量"


def test_a_card_shown_before_a_question_goes_with_it_to_the_chat_and_not_again_at_the_end():
    r, *_ = agent_runner([D("show", kind="list", rows=[{"title": "甲方案", "text": "便宜"}, {"title": "乙方案", "text": "快"}]),
                          D("ask_user", question="要哪个？", options=[{"title": "甲方案"}, {"title": "乙方案"}]),
                          D("finish", result="好，用甲方案")])
    events = []
    r.notify = lambda kind, payload: events.append((kind, payload))
    r.say("比较一下两个方案")
    assert wait_end(r)["status"] == "waiting"
    r.say("1")
    end = time.time() + 3
    while r.state()["status"] != "done" and time.time() < end:
        time.sleep(0.01)
    ask = next(p for k, p in events if k == "ask")
    assert "甲方案" in ask["lead"] and ask["text"] == "要哪个？"
    done = next(p for k, p in events if k == "end")
    assert "甲方案" not in done["body"].replace("好，用甲方案", "")


def test_words_said_right_after_a_share_starts_go_to_it_and_are_not_the_next_job():
    """分享、审核交过来去发的：还没动手你就补了一句，马上给它，不排成下一件事，也不当成它随后那个问题的回答。"""
    import threading

    from cyber_worker.engine.coordinator import Route
    gate, thinking, rosters = threading.Event(), threading.Event(), []
    r, _, _, asked = agent_runner([D("ask_user", question="微信没登录，怎么登录？"), D("finish", result="好")])
    decide = r._plan

    def slow(*a, **k):
        thinking.set()
        gate.wait(3)
        return decide(*a, **k)
    r._plan = slow

    def route(words, roster, history):
        rosters.append(roster)
        return Route("steer", roster[0]["id"])
    r._route = route
    r.start("用平板发：没登录就先问我", one_off=True, shown="把这张图分享到朋友圈",
            post={"id": 1, "platform": "微信朋友圈", "text": "试一下"})
    assert thinking.wait(3)
    assert r.say("设成私密")[1] is True and r._queued == []
    assert rosters[0][0]["post"] == "微信朋友圈，正文「试一下」"
    gate.set()
    end = time.time() + 3
    while len(asked) < 2 and time.time() < end:
        time.sleep(0.01)
    assert "设成私密" in asked[1]["steers"]
    assert not any(t["answer"] for t in r.state()["talk"])


def test_a_one_line_answer_written_with_a_change_does_not_swallow_what_was_read():
    r, _, _, _ = agent_runner([D("read_file", path="体检.txt"), D("app_do", action="schedule.add", args={}, answer="提醒设好了"),
                               D("finish", result="1 月 14 日 7:30 去，提醒也设好了")])
    r._read_local = lambda *_: "读了「体检.txt」：\n" + as_data("市场部 1 月 14 日 7:30")

    class Reg:
        def run(self, name, args, said=""):
            return {"say": "新建了定时任务", "card": None}

        def query(self, what, name=""):
            return ""
    r.actions = Reg()
    r.start("体检哪天去？再加个提醒")
    assert wait_end(r)["result"].startswith("1 月 14 日 7:30 去")


def test_go_ahead_goes_to_the_one_asking_even_if_the_coordinator_would_start_a_new_job():
    from cyber_worker.engine.coordinator import Route
    r, *_ = agent_runner([D("ask_user", question="照片没收到"), D("finish", result="好")])
    r.say("帮我算一下")
    assert wait_end(r)["status"] == "waiting"
    r._route = lambda *_a: Route("dispatch", title="直接做就行")
    assert r.say("直接做就行")[1] is True
    end = time.time() + 3
    while r.state()["status"] != "done" and time.time() < end:
        time.sleep(0.01)
    assert r.state()["status"] == "done"
