"""语音消息：按样子认（时长 + 波形 / 喇叭），换成「[语音 5 秒]」；打出来的「5s」不算；几条挨着的一次听完。"""
import cv2
import numpy as np
import pytest

from cyber_worker.adapters import voice_notes as adapter
from cyber_worker.automation import listen
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.schema import Workflow
from cyber_worker.automation.vision import voice_notes
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.automation.vision.read import read_region
from cyber_worker.engine.ports.monitor import VoiceUnheard
from cyber_worker.engine.ports.speech import Segment


def bubble(img, x, y, text_at, drawn=True, color=(245, 245, 245), w=130):
    """一个气泡：时长画成两小块（当字），drawn 时左边画几条波形。"""
    cv2.rectangle(img, (x, y), (x + w, y + 40), color, -1)
    cv2.rectangle(img, (text_at, y + 13), (text_at + 16, y + 27), (40, 40, 40), -1)
    if drawn:
        for k in range(8):
            cv2.line(img, (x + 14 + 6 * k, y + 12), (x + 14 + 6 * k, y + 28), (40, 40, 40), 2)


def chat():
    img = np.full((500, 420, 3), 255, np.uint8)
    rng = np.random.default_rng(1)
    for x, y in ((12, 60), (12, 140), (12, 220), (366, 300)):
        img[y:y + 40, x:x + 40] = rng.integers(0, 200, (40, 40, 3), dtype=np.uint8)
    cv2.rectangle(img, (66, 60), (260, 100), (240, 240, 240), -1)
    bubble(img, 66, 140, 160)
    bubble(img, 66, 220, 160)
    bubble(img, 226, 300, 320, color=(105, 236, 149))
    boxes = [TextBox("今天好累", 80, 71, 80, 18, .99),
             TextBox("川…", 76, 150, 60, 20, .8), TextBox("5s", 158, 151, 20, 18, .99), TextBox("转文字", 206, 151, 50, 18, .99),
             TextBox('3"', 158, 231, 20, 18, .99), TextBox('4"', 318, 311, 20, 18, .99)]
    return img, boxes


@pytest.mark.parametrize("text,seconds", [("5s", 5), ('12"', 12), ("5″", 5), ("7秒", 7), ("0:05", 5), ("1:02", 62), (')))5"', 5),
                                          ("川…6s", 6), ("5", None), ("约5s", None), ("第5秒", None), ("0:00", None)])
def test_length_as_apps_write_it(text, seconds):
    assert voice_notes.seconds_of(text) == seconds


def test_voice_messages_are_read_as_voice():
    img, boxes = chat()
    got = [(b.who, b.text) for b in read_region(img, 1.0, (0, 0, 420, 500), lambda c: boxes)]
    assert got == [("对方", "今天好累"), ("对方", "[语音 5 秒]"), ("对方", "[语音 3 秒]"), ("我", "[语音 4 秒]")]


def test_typed_length_and_plain_ground_are_not_voice():
    img = np.full((200, 420, 3), 255, np.uint8)
    bubble(img, 66, 40, 100, drawn=False, w=80)
    typed = TextBox("5s", 98, 51, 20, 18, .99)
    loose = TextBox("0:05", 200, 150, 40, 18, .99)
    assert voice_notes.find(img, [typed, loose]) == []


class Sound:
    """假的声音来源：点第几条就放第几条；auto：上一条放完自己接着放。"""

    def __init__(self, auto):
        self.auto, self.t, self.on, self.playing, self.pressed, self.queue = auto, 0.0, None, None, [], []

    def tap(self, on):
        self.on = on
        return self

    def stop(self):
        self.on = None

    def press(self, i, seconds):
        def go():
            self.pressed.append(i)
            self.playing = (self.t + 0.2, self.t + 0.2 + seconds)
        return go

    def sleep(self, s):
        self.t += s
        loud = self.playing and self.playing[0] <= self.t < self.playing[1]
        if self.playing and self.t >= self.playing[1] + 0.5 and self.auto and len(self.pressed) == 1 and not self.queue:
            self.queue.append(1)
            self.playing = (self.t, self.t + 2)
        self.on(self.t - s, np.full(int(48_000 * s), 0.3 if loud else 0.0, np.float32))


@pytest.mark.parametrize("auto,pressed", [(True, [0]), (False, [0, 1])])
def test_notes_in_a_row_are_heard_once_each(auto, pressed):
    s = Sound(auto)
    got = listen.record_each(s.tap, [(s.press(0, 3), 3.0), (s.press(1, 2), 2.0)], clock=lambda: s.t, sleep=s.sleep)
    assert s.pressed == pressed and s.on is None
    assert [h.seconds for h in got] == pytest.approx([3.3, 2.3], abs=0.5)


class Speech:
    def __init__(self, ok=True):
        self.ok = ok

    def available(self):
        return self.ok

    def transcribe(self, samples, rate):
        return [Segment(0, 1, f"第{int(samples[0])}条")]


class IO:
    def __init__(self, device="S1"):
        self.device = device

    def locate_window(self, window, avoid=()):
        return WindowGeometry(0, 0, 420, 500, 1.0, device=self.device)

    def capture(self, geo):
        return chat()[0]


class Eyes:
    def read(self, img):
        return chat()[1]


def listen_to(lengths, io=None, speech=None, aloud=False, played=None):
    workflow = Workflow.model_validate({"name": "t", "window": {"app": "x", "width": 420, "height": 500},
                                "steps": [{"id": "s01", "action": "read", "x": 0, "y": 0, "w": 420, "h": 500}]})

    def play(geo, notes, aloud=False):
        (played if played is not None else []).extend(notes)
        return [listen.Heard(np.array([i + 1.0]), 1, True) for i in range(len(notes))]
    return adapter.hear(io or IO(), Eyes(), workflow, workflow.steps[0], lengths, speech or Speech(), aloud, play)


def test_presses_only_their_voice_messages():
    played = []
    assert listen_to((5, 3), played=played) == ["第1条", "第2条"]
    assert [round(r[1]) for r, _ in played] == [140, 220]  # 自己发的 4 秒那条不点
    assert listen_to((3,)) == ["第1条"]


@pytest.mark.parametrize("kw,need", [({"speech": Speech(False)}, "model"), ({"io": IO("")}, "aloud"), ({"lengths": (9,)}, "")])
def test_says_why_it_could_not_listen_without_pressing(kw, need):
    played = []
    with pytest.raises(VoiceUnheard) as e:
        listen_to(kw.pop("lengths", (5, 3)), played=played, **kw)
    assert e.value.need == need and not played


def test_on_the_computer_only_after_the_user_agrees():
    assert listen_to((5, 3), io=IO(""), aloud=True) == ["第1条", "第2条"]


def test_a_waveform_read_as_characters_is_still_voice():
    img = np.full((200, 420, 3), 255, np.uint8)
    bubble(img, 66, 40, 160)                                       # 波形和时长认成一块：「小小5"」
    glued = TextBox('小小5"', 78, 51, 96, 18, .72)
    assert [n.seconds for n in voice_notes.find(img, [glued])] == [5]
    img = np.full((200, 420, 3), 255, np.uint8)
    bubble(img, 66, 40, 160, drawn=False)                          # 没画波形：真打的「等我5秒」
    assert voice_notes.find(img, [TextBox("等我5秒", 78, 51, 96, 18, .99)]) == []


def test_the_steady_recorder_is_used_first(monkeypatch, tmp_path):
    from cyber_worker.automation import program_audio
    from cyber_worker.automation.io import mac_audio
    from cyber_worker.automation.io.mac import process_audio

    def fake(name, works):
        class Tap:
            error = "坏了"

            def __init__(self, *a, **kw):
                self.name = name

            def start(self):
                return works
        return Tap
    monkeypatch.setattr(program_audio.sys, "platform", "darwin")
    monkeypatch.setattr(program_audio, "helper", tmp_path)
    monkeypatch.setattr(mac_audio, "AppAudioTap", fake("app", True))
    monkeypatch.setattr(process_audio, "ProcessAudioTap", fake("process", True))
    assert program_audio.start(1, print).name == "process"
    monkeypatch.setattr(process_audio, "ProcessAudioTap", fake("process", False))
    assert program_audio.start(1, print).name == "app"


def test_without_a_silent_way_nothing_is_played_aloud_unasked(monkeypatch, tmp_path):
    from cyber_worker.automation import program_audio
    from cyber_worker.automation.io.mac import process_audio
    monkeypatch.setattr(program_audio.sys, "platform", "darwin")
    monkeypatch.setattr(program_audio, "helper", tmp_path)
    monkeypatch.setattr(process_audio.ProcessAudioTap, "start", lambda self: False)
    with pytest.raises(listen.ListenError):
        program_audio.start(1, print, aloud=False)
    assert not program_audio.can_mute()                            # 辅助程序没装好：先问能不能外放
    (tmp_path / "Contents/MacOS").mkdir(parents=True)
    assert program_audio.can_mute()


def test_a_length_the_whole_page_reading_missed_is_read_again():
    img = np.full((200, 420, 3), 235, np.uint8)
    cv2.rectangle(img, (66, 40), (190, 80), (255, 255, 255), -1)
    cv2.rectangle(img, (78, 52), (88, 68), (30, 30, 30), -1)       # 喇叭
    cv2.putText(img, "4''", (98, 67), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (30, 30, 30), 1)
    face, seen = (16, 40, 40, 40), []

    def read_line(piece):
        seen.append(piece.shape[1])
        return ")" if len(seen) == 1 else '4"'
    boxes = voice_notes.recover(img, [], [face], 18, read_line)
    assert [n.seconds for n in voice_notes.find(img, boxes)] == [4] and len(seen) == 2
    assert voice_notes.recover(img, [TextBox("好的呀", 80, 51, 50, 18, .99)], [face], 18, read_line)[0].text == "好的呀"
    cv2.rectangle(img, (76, 50), (90, 70), (255, 255, 255), -1)    # 只剩一截：不是语音
    assert voice_notes.recover(img, [], [face], 18, lambda p: '4"') == []
