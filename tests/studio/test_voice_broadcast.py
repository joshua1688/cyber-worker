"""语音播报的接口和设置：没下载打不开、关着和免打扰不出声、换声音只认有的。"""
import io
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from studio_fakes import client  # noqa: F401

from cyber_worker.engine.voice_cast import VOICES
from cyber_worker.studio import server
from cyber_worker.studio.routes import voice_broadcast


class Voice:
    ready = True

    def __init__(self):
        self.asked = []

    def available(self):
        return self.ready

    def say(self, lines):
        self.asked += [(x.text, x.preset) for x in lines]
        return b"RIFF"

    def close(self): ...


@pytest.fixture
def voice(client):  # noqa: F811
    v = client.app.state.studio.voice = Voice()
    return v


def test_every_voice_has_a_sample():
    folder = Path(server.__file__).parent / "static" / "voices"
    assert {p.stem for p in folder.glob("*.m4a")} == {v.name for v in VOICES}


def test_silent_until_turned_on(client, voice):  # noqa: F811
    assert client.post("/api/voice/say", json={"text": "找到了"}).status_code == 204
    client.patch("/api/settings", json={"voice_broadcast": True, "voice_name": "灵晓声"})
    r = client.post("/api/voice/say", json={"text": "找到了！"})
    assert r.content == b"RIFF" and voice.asked == [("找到了！", "灵晓声_高兴")]


def test_quiet_hours_win(client, voice):  # noqa: F811
    client.patch("/api/settings", json={"voice_broadcast": True, "quiet_hours": True, "quiet_from": "00:00", "quiet_to": "00:00"})
    assert client.post("/api/voice/say", json={"text": "找到了"}).status_code == 204 and not voice.asked


def test_quiet_hours_only_silence_the_speaker_not_the_recording(client, voice):  # noqa: F811
    client.patch("/api/settings", json={"voice_broadcast": True, "quiet_hours": True, "quiet_from": "00:00", "quiet_to": "00:00"})
    tape = io.BytesIO()
    with wave.open(tape, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44_100)
        w.writeframes(b"\x00\x40" * 4410)
    voice.say = lambda lines: tape.getvalue()
    st, heard = client.app.state.studio, []
    st.live.capture_of = lambda run: SimpleNamespace(audio=lambda at, pcm: heard.append(pcm.max()))
    voice_broadcast.narration_of(st).begin("r1", 1, SimpleNamespace(think="找到了", moment=""))
    end = time.monotonic() + 3
    while not heard and time.monotonic() < end:
        time.sleep(0.02)
    assert heard and max(heard) > 0
    assert client.post("/api/voice/say", json={"text": "找到了"}).status_code == 204  # 喇叭照样不响


def test_sounds_in_recordings_have_their_own_switches(client, voice):  # noqa: F811
    st = client.app.state.studio
    client.patch("/api/settings", json={"voice_broadcast": False, "play_sounds": False})
    assert voice_broadcast.recorded(st) and st.live.record_sound_on()  # 喇叭都关着，录像照录
    client.patch("/api/settings", json={"recording_effects": False, "voice_broadcast": True})
    assert not st.live.record_sound_on() and voice_broadcast.aloud(st)
    voice.ready = False
    assert not voice_broadcast.recorded(st)  # 没下载组件


def test_unknown_voice_is_refused(client, voice):  # noqa: F811
    assert client.patch("/api/settings", json={"voice_name": "谁"}).status_code == 422
    assert client.get("/api/settings").json()["voice_ready"] is True


def test_voice_follows_the_persona_until_one_is_picked(client, voice):  # noqa: F811
    def now():
        return client.get("/api/settings").json()["voice_name"]

    class Store:
        rows = ()

        def load(self):
            return self.rows

    store = client.app.state.studio.app.persona_store = Store()

    def persona(sex):
        store.rows = [{"name": "小张", "gender": sex}]

    assert now() == "灵江"
    persona("女")
    assert now() == "灵未央"
    client.patch("/api/settings", json={"voice_name": "灵晓声"})
    assert now() == "灵晓声"  # 自己挑过的不跟着变
    persona("男")
    assert now() == "灵晓声"
    client.patch("/api/settings", json={"voice_name": "灵江"})  # 挑回默认的：又跟着性别走
    persona("女")
    client.patch("/api/settings", json={"voice_broadcast": True})
    client.post("/api/voice/say", json={"text": "打开看看"})
    assert now() == "灵未央" and voice.asked[0][1].startswith("灵未央")


def test_one_step_is_read_by_one_page_only(client, voice):  # noqa: F811
    client.patch("/api/settings", json={"voice_broadcast": True})
    first, second, later = (client.post("/api/voice/say", json={"text": "找到了", "step": s}) for s in ("r1:3", "r1:3", "r1:4"))
    assert (first.status_code, second.status_code, later.status_code) == (200, 204, 200)
    assert "X-Voice-Elsewhere" in second.headers and len(voice.asked) == 2


def test_a_new_step_goes_to_the_recording_without_a_page(client, voice):  # noqa: F811
    from types import SimpleNamespace
    st, got = client.app.state.studio, threading.Event()
    voice.say = lambda lines: (voice.asked.append(lines[0].text), got.set())[1]
    st.live.capture_of = lambda run: SimpleNamespace(audio=lambda at, pcm: None)
    st.narration = voice_broadcast.narration_of(st)
    client.patch("/api/settings", json={"recording_voice": False, "voice_broadcast": True})  # 喇叭念、录像里不要
    st.narration.begin("r1", 1, SimpleNamespace(think="找到了", moment=""))
    assert not got.wait(0.3)
    client.patch("/api/settings", json={"recording_voice": True})  # 打开：正在做的这一步马上念
    assert got.wait(2) and voice.asked == ["找到了。"]


def test_turning_it_back_on_lets_the_current_step_be_read_again(client, voice):  # noqa: F811
    def ask():
        return client.post("/api/voice/say", json={"text": "找到了", "step": "r1:3"}).status_code

    client.patch("/api/settings", json={"voice_broadcast": True})
    assert (ask(), ask()) == (200, 204)
    client.patch("/api/settings", json={"voice_broadcast": False})
    client.patch("/api/settings", json={"voice_broadcast": True})
    assert (ask(), ask()) == (200, 204)


def test_the_phone_live_view_hears_the_narration(client, voice):  # noqa: F811
    tape = io.BytesIO()
    with wave.open(tape, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44_100)
        w.writeframes(b"\x00\x40" * 44_100)
    voice.say = lambda lines: tape.getvalue()
    st = client.app.state.studio
    st.live.watched_run = lambda: "r1"
    client.patch("/api/settings", json={"voice_broadcast": True, "recording_voice": False})
    with client.websocket_connect("ws://127.0.0.1:9999/api/assistant/audio") as phone:
        end = time.monotonic() + 3
        while not st.narration.phones.active and time.monotonic() < end:
            time.sleep(0.02)
        st.live.on_step("r1", 2, SimpleNamespace(think="找到了", moment=""))
        assert phone.receive_json() == {"speaking": True}  # 声波跟着动：说在那段声音前面
        assert any(any(phone.receive_bytes()) for _ in range(5))


@pytest.mark.parametrize("before,device,mode,after", [
    ((True, "all"), "computer", "off", (True, "phone")),      # 电脑静音，手机照念
    ((True, "all"), "phone", "off", (True, "computer")),
    ((True, "phone"), "phone", "off", (False, "phone")),      # 最后一台也不念：总开关关，原来选的留着
    ((True, "phone"), "computer", "on", (True, "all")),
    ((False, "phone"), "computer", "on", (True, "computer")),  # 关着时打开哪台就只有哪台
    ((True, "all"), "phone", "only", (True, "phone")),
    ((True, "computer"), "all", "off", (False, "computer")),
    ((False, "computer"), "all", "on", (True, "all"))])
def test_each_device_is_silenced_on_its_own(client, voice, before, device, mode, after):  # noqa: F811
    client.patch("/api/settings", json={"voice_broadcast": before[0], "voice_device": before[1]})

    def now():
        cfg = client.app.state.studio.app.config.studio
        return cfg.voice_broadcast, cfg.voice_device

    done = client.app.state.studio.actions.run("voice.device", {"device": device, "mode": mode})
    assert now() == after
    client.app.state.studio.actions.undo(done["card"]["id"])
    assert now() == before


def test_here_is_the_device_the_words_came_from(client, voice):  # noqa: F811
    st = client.app.state.studio
    client.patch("/api/settings", json={"voice_broadcast": True, "voice_device": "all"})
    st.live.said_on = "phone"
    st.actions.run("voice.device", {"device": "here", "mode": "off"})
    assert voice_broadcast.aloud(st) and not voice_broadcast.aloud(st, "phone")
    st.live.said_on = "chat"  # 聊天软件里说的：猜不出是哪台，要问
    with pytest.raises(ValueError, match="问用户"):
        st.actions.run("voice.device", {"device": "here", "mode": "off"})


def test_only_the_picked_device_speaks(client, voice):  # noqa: F811
    client.patch("/api/settings", json={"voice_broadcast": True, "voice_device": "phone"})
    assert client.post("/api/voice/say", json={"text": "找到了"}).status_code == 204 and not voice.asked
    assert client.get("/api/phone/look").json()["voice_device"] == "phone"
