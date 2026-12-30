"""语音对话的连接：说一句 → 出字、出声、记进聊天；差组件时说清楚去哪下载；新开的一处把旧的接过去。"""
import json
import time
from types import SimpleNamespace

import numpy as np
import pytest
from studio_fakes import client  # noqa: F401

from cyber_worker.engine.ports.llm import text_reader
from cyber_worker.infra.speech import turn_end, vad
from cyber_worker.studio.routes import voice_broadcast
from cyber_worker.studio.routes.voice_talk import brief

URL = "ws://127.0.0.1:9999/api/voice/talk"
SPEECH, HUSH = b"\0\x40" * 512, b"\0\0" * 512


class Ears:
    ready = True

    def available(self):
        return self.ready

    def transcribe(self, samples, rate):
        return [SimpleNamespace(text="你好呀")] if np.abs(samples).max() > 0.1 else []


class Mouth(Ears):
    def __init__(self):
        self.said = []

    def warm(self): ...

    def close(self): ...

    def stream(self, line, stop):
        self.said.append((line.text, line.preset))
        yield b"\1\0" * 400


class Brain:
    def chat(self, messages, **more):
        text = "否" if more.get("max_tokens") else "说|老板，来啦！今天干点啥？"
        if text_reader() is not None:
            text_reader()(text)
        return text


@pytest.fixture
def talk(client, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(vad, "SpeechMeter", lambda model: lambda frame: float(np.abs(frame).max() > 0.1))
    monkeypatch.setattr(turn_end, "TurnEnd", lambda model: lambda voice: 1.0)
    st = client.app.state.studio
    st.live.speech, st.voice, st.app.llm, st.live.speech_models = Ears(), Mouth(), Brain(), tmp_path
    return client


def until(ws, kind):
    got = []
    while True:
        m = ws.receive()
        got.append(m["bytes"] if m.get("bytes") is not None else json.loads(m["text"]))
        if isinstance(got[-1], dict) and got[-1]["type"] == kind:
            return got


def hello(ws):
    ws.send_text(json.dumps({"persona": "嘴贫"}))
    assert until(ws, "ready")[-1]["quiet"] in (True, False)


def test_one_turn_is_shown_spoken_and_kept_in_the_chat(talk):
    st = talk.app.state.studio
    with talk.websocket_connect(URL) as ws:
        hello(ws)
        assert not voice_broadcast.aloud(st)  # 对话时想法不念，两个声音不叠
        ws.send_bytes(SPEECH * 12 + HUSH * 25)
        got = until(ws, "answered")
        sound = [x for x in got if isinstance(x, bytes)]
        turn = next(x["turn"] for x in got if isinstance(x, dict) and x["type"] == "thinking")
        assert "".join(x["text"] for x in got if isinstance(x, dict) and x["type"] == "say") == "老板，来啦！今天干点啥？"
        assert sound and all(int.from_bytes(x[:4], "little") == turn for x in sound)
        assert len({preset for _, preset in st.voice.said}) == 1  # 一轮一个语气
        ws.send_text(json.dumps({"turn": turn, "played": 9}))
        ws.send_text("乱写的")
        ws.send_bytes(HUSH * 5)
        until(ws, "listening")
    for _ in range(100):
        if kept := [e for e in st.live.transcript() if e["kind"] == "chat"]:
            break
        time.sleep(0.02)
    assert kept[0]["you"] == "你好呀" and kept[0]["text"].startswith("老板")
    assert st.talking is None


def test_quiet_hours_show_words_without_sound(talk):
    talk.patch("/api/settings", json={"quiet_hours": True, "quiet_from": "00:00", "quiet_to": "00:00"})
    with talk.websocket_connect(URL) as ws:
        hello(ws)
        ws.send_bytes(SPEECH * 12 + HUSH * 25)
        got = until(ws, "answered")
        assert not [x for x in got if isinstance(x, bytes)] and any(x["type"] == "say" for x in got)


def test_missing_parts_say_where_to_get_them(talk):
    talk.app.state.studio.voice.ready = False
    with talk.websocket_connect(URL) as ws:
        assert until(ws, "over")[-1]["why"] == "先到 设置 › 功能组件 里下载「语音播报」，下载好就能语音对话"


def test_a_second_place_takes_over(talk):
    with talk.websocket_connect(URL) as one:
        hello(one)
        with talk.websocket_connect(URL) as two:
            hello(two)
            assert until(one, "over")[-1]["why"] == "在另一处接着说了"


def test_long_results_are_read_only_at_the_start():
    assert brief(["短的。"]) == ["短的。"]
    assert brief(["一" * 60 + "。", "二" * 60 + "。"]) == ["一" * 60 + "。", "剩下的在屏幕上。"]


def test_work_goes_to_the_helper_and_deleting_needs_a_click(talk, monkeypatch):
    live, given = talk.app.state.studio.live, []
    monkeypatch.setattr(live, "_spawn", lambda text, persona="", **kw: given.append((text, kw)) or "r1")
    assert live.voice_do("开下微信", "好，我去开。", "打开微信") == ""
    assert given == [("开下微信", {"hunch": "好，我去开。", "intent": "打开微信"})]
    options = [{"title": "删除", "danger": True}, {"title": "算了"}]
    run = SimpleNamespace(id="r2", status="waiting", note="删掉吗？", options=options)
    monkeypatch.setattr(live, "_busy", lambda: [SimpleNamespace(run=run)])
    assert "屏幕" in live.voice_do("删除", "", "删除") and len(given) == 1
    seen = set()
    monkeypatch.setattr(live, "transcript", lambda: [{"kind": "run", "run": {"id": "a", "status": "done", "result": "找到了。"}},
                                                     {"kind": "run", "run": {"id": "b", "status": "stopped", "result": "停了"}}])
    assert live.voice_news(seen) == ["找到了。", "删掉吗？ 删除，还是算了？"] and live.voice_news(seen) == []
