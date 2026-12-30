"""手机 App 的通知、直接回话、按住说话。"""
import time

import numpy as np
import pytest
from studio_fakes import client  # noqa: F401

from cyber_worker.engine.notify import asked
from cyber_worker.engine.ports.notify import DONE, Button, Notice
from cyber_worker.engine.ports.speech import Segment, SpeechUnavailable
from cyber_worker.infra.notify.phone import BOT_ID, PhoneChannel, item_of
from cyber_worker.studio.phone_access import PHONE_HEADER


def _state(client):  # noqa: F811
    return client.app.state.studio


def _wait(channel, n, after=0):
    for _ in range(100):
        if len(got := channel.since(after)) >= n:
            return got
        time.sleep(.02)
    raise AssertionError(channel.since(after))


def test_question_becomes_buttons_and_goes_away_once_answered(client):  # noqa: F811
    st = _state(client)
    st.live.notify("ask", {"run_id": "r1", "title": "找视频", "text": "下哪个？",
                             "options": [{"title": "第一集"}, {"title": "第二集"}]})
    one = _wait(st.phone_channel, 1)[0]
    assert one["run"] == "r1" and one["text"].startswith("下哪个？")
    assert [b["reply"] for b in one["buttons"]] == ["1", "2"]
    st.live.notify("status", {"run_id": "r1", "phase": "wait"})
    st.live.notify("status", {"run_id": "r1", "phase": "think"})
    assert _wait(st.phone_channel, 2)[1:] == [{"id": st.phone_channel.since(0)[1]["id"], "gone": "r1"}]


def test_finished_work_is_told_once_and_said_on_the_phone_gets_the_answer(client):  # noqa: F811
    st = _state(client)
    end = {"task": True, "status": "done", "title": "下载第 3 集", "text": "下好了", "seconds": 5}
    st.live.notify("end", {"run_id": "a", **end})
    assert _wait(st.phone_channel, 1)[0]["text"].startswith("做完了：下载第 3 集")
    st.notifier.claim(BOT_ID, "b", False, "下载第 3 集")
    st.live.notify("working", {"run_id": "b", "title": "下载第 3 集"})  # 不另发「开始做」
    st.live.notify("end", {"run_id": "b", **end})
    got = _wait(st.phone_channel, 2)
    time.sleep(.1)
    assert [x["text"] for x in st.phone_channel.since(got[0]["id"])] == ["下好了"]


def test_link_buttons_and_too_many_buttons_are_left_out():
    assert item_of(Notice("ask", "", buttons=(Button("输密码", "1", "http://x"), Button("算了", "2"))))["buttons"] == []
    assert item_of(asked("选哪个", [{"title": str(i)} for i in range(4)]))["buttons"] == []


def test_local_paths_never_leave_and_old_ones_are_dropped(tmp_path, monkeypatch):
    pic = tmp_path / "a.png"
    pic.write_bytes(b"x")
    ch = PhoneChannel()
    ch.send(Notice(DONE, "好了", images=(str(pic),)))
    (one,) = ch.since(0)
    assert one["image"] is True and str(tmp_path) not in str(one) and ch.image(one["id"]) == pic
    now = time.time()
    monkeypatch.setattr("cyber_worker.infra.notify.phone.time.time", lambda: now + 13 * 3600)
    assert ch.since(0) == []


def test_reply_to_an_answered_question_is_refused(client, monkeypatch):  # noqa: F811
    st, heard = _state(client), []
    monkeypatch.setattr(st.notifier, "say", lambda text: heard.append(text) or ("r", True))
    status = {"status": "running"}
    monkeypatch.setattr(st.live, "run_status", lambda _id: status)
    assert client.post("/api/phone/reply", json={"text": "1", "run": "r1"}).status_code == 409
    status["status"] = "waiting"
    assert client.post("/api/phone/reply", json={"text": "1", "run": "r1"}).status_code == 200
    assert client.post("/api/phone/reply", json={"text": " "}).status_code == 400
    for _ in range(50):
        if heard:
            break
        time.sleep(.02)
    assert heard == ["1"]


def test_what_you_say_in_the_app_is_claimed_by_the_phone(client, monkeypatch):  # noqa: F811
    st = _state(client)
    monkeypatch.setattr(st.live, "say", lambda *_a: ("r9", False))
    client.post("/api/assistant/run", json={"text": "你好"})
    assert "r9" not in st.notifier._origin
    client.post("/api/assistant/run", json={"text": "你好"}, headers={PHONE_HEADER: "p1"})
    assert st.notifier._origin["r9"] == (BOT_ID, "")


def test_speech(client, monkeypatch):  # noqa: F811
    st, got = _state(client), []

    class Fake:
        def transcribe(self, samples, rate):
            got.append((len(samples), rate, float(samples.max())))
            return [Segment(0, 1, "你好，"), Segment(1, 2, "下一集。")]
    monkeypatch.setattr(st.live, "speech", Fake(), raising=False)
    sound = np.full(16000, 16384, "<i2").tobytes()
    assert client.post("/api/phone/speech", content=sound).json() == {"text": "你好，下一集。"}
    assert got == [(16000, 16000, .5)]
    assert client.post("/api/phone/speech", content=b"\0" * 100).json() == {"text": ""}

    def missing(*_a):
        raise SpeechUnavailable("没有")
    monkeypatch.setattr(st.live.speech, "transcribe", missing, raising=False)
    assert "功能组件" in client.post("/api/phone/speech", content=sound).json()["detail"]


@pytest.mark.parametrize("path", ["/api/phone/image/1"])
def test_missing_image(client, path):  # noqa: F811
    assert client.get(path).status_code == 404


def test_phone_picture_viewer_shares_no_class_with_post_cards():
    """手机页两份样式都在：看图页的类名和发帖卡片重了，绝对定位会套到聊天里的卡片上，图飘到左上角。"""
    import re
    from pathlib import Path
    css = Path(__file__).parents[2] / "src/cyber_worker/studio/static/css"
    names = [set(re.findall(r"\.(pv-[a-z0-9-]+)", (css / f).read_text(encoding="utf-8")))
             for f in ("phone-viewer.css", "post-view.css")]
    assert not names[0] & names[1]
