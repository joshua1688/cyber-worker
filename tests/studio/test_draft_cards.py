"""聊天里的回复卡片：写好了告诉你、在那里确认、自动发能拦下；聊天往下走了、关了自动发就不再自己发。"""
import datetime

import pytest
from fastapi.testclient import TestClient
from test_wingman_api import make

from cyber_worker.studio.server import create_app


@pytest.fixture
def c(tmp_path):
    app, executor = make(tmp_path, [])
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as client:
        st = client.st = client.app.state.studio
        client.said = []
        st.live._emit = lambda *a, **k: None
        st.hub.publish = client.said.append
        st.draft_cards._publish = client.said.append
        st.wingman.start("小雨", app="微信", monitor="和小雨的聊天")
        yield client
    executor.shutdown()


def add(c, **meta):
    return c.st.review.add(app="WeChat", to="小雨", draft="那早点休息呀", said="今天好累", source="automation",
                           meta={"wingman": "小雨", "wait_min": 3, **meta})


def run(c, name, **args):
    return c.post("/api/commands/run", json={"id": name, "args": args})


def cards(c):
    return [e for e in c.get("/api/assistant/transcript").json()["items"] if e["kind"] == "draft"]


def status(c, i):
    return c.st.review.queue.get(i).status


def test_a_new_draft_is_told_in_the_chat_and_confirmed_there(c):
    i = add(c)
    [e] = cards(c)
    assert e["text"] == "小雨回你了，我写了一句"
    assert (e["card"]["who"], e["card"]["app"], e["card"]["said"], e["card"]["status"]) == ("小雨", "微信", "今天好累", "pending")
    assert run(c, "review.send", id=i, text="早点睡").status_code == 200
    [e] = cards(c)  # 还是那一张，换了样子
    assert e["card"]["status"] == "approved" and e["card"]["text"] == "早点睡" and e["card"]["send_after"]
    pushed = [x for x in c.said if x["type"] == "draft_card"]
    assert [x["fresh"] for x in pushed] == [True, False]


def test_a_held_opener_shows_up_only_when_it_is_released(c):
    later = (datetime.datetime.now() + datetime.timedelta(hours=1)).isoformat()
    i = add(c, hold=True, show_at=later)
    assert cards(c) == []
    c.st.review.queue._queue.update(i, meta='{"wingman": "小雨", "hold": true, "show_at": "2020-01-01T00:00:00"}')
    c.st.review.release()
    assert cards(c)[0]["text"] == "小雨还没来找你，我想了句开头"


def test_the_assistants_own_drafts_get_no_card(c):
    c.st.review.add(app="QQ", to="张三", draft="好")
    assert cards(c) == []


def test_auto_send_queues_without_asking_and_can_be_stopped(c):
    assert run(c, "wingman.auto", who="小雨", value=True).status_code == 200
    assert c.get("/api/review/wingman").json()["people"][0]["auto"] is True
    i = add(c)
    [e] = cards(c)
    assert status(c, i) == "approved" and e["card"]["auto"] and e["text"] == ""
    assert c.st.review.queue.get(i).send_after > datetime.datetime.now().isoformat()
    assert run(c, "review.withdraw", id=i).status_code == 200
    assert status(c, i) == "pending" and not cards(c)[0]["card"]["auto"]


def test_auto_send_still_asks_when_only_the_user_knows(c):
    run(c, "wingman.auto", who="小雨", value=True)
    assert status(c, add(c, check="周六去不去")) == "pending"


@pytest.mark.parametrize("command,args", [("wingman.auto", {"value": False}), ("wingman.pause", {}), ("wingman.stop", {})])
def test_turning_it_off_takes_back_what_is_waiting(c, command, args):
    run(c, "wingman.auto", who="小雨", value=True)
    i = add(c)
    assert run(c, command, who="小雨", **args).status_code == 200
    assert status(c, i) == "pending"


def test_moving_on_drops_auto_ones_but_not_confirmed_ones(c):
    mine = add(c)
    run(c, "review.send", id=mine)
    run(c, "wingman.auto", who="小雨", value=True)
    auto = add(c)
    c.st.review.supersede("小雨")
    assert (status(c, mine), status(c, auto)) == ("approved", "rejected")


def test_the_assistant_turns_it_on_only_when_the_user_said_so(c):
    with pytest.raises(ValueError, match="没明说"):
        c.st.actions.run("wingman.auto", {"who": "小雨", "value": True}, said="小雨回我了吗")
    c.st.actions.run("wingman.auto", {"who": "小雨", "value": True}, said="小雨的以后自动发就行")
    assert c.st.wingman.get("小雨").auto


def test_what_was_handed_over_can_not_be_taken_back(c):
    i = add(c)
    c.st.review.queue.update(i, status="sending")
    assert run(c, "review.withdraw", id=i).status_code == 409
