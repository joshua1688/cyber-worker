"""回答问题：同一句话到了两遍（两个页面、连点）只算一次。"""
import time

from live_fakes import D, agent_runner, wait_end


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
