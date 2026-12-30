"""语音播报进录像：后台自己放，不靠页面；换句、关掉时停得住，变速不变调。"""
import io
import time
import wave
from types import SimpleNamespace as NS

import numpy as np

from cyber_worker.automation.broadcast.audio import RATE, AudioMix
from cyber_worker.automation.broadcast.narration import Narration, stretch

SRC = 44_100


def tone(sec, hz=440):
    return (np.sin(np.arange(int(sec * SRC)) * 2 * np.pi * hz / SRC) * 0.5).astype(np.float32)


def wav(sec):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SRC)
        w.writeframes((tone(sec) * 32767).astype("<i2").tobytes())
    return out.getvalue()


class Capture:
    def __init__(self):
        self.got = []

    def audio(self, at, pcm):
        self.got.append((at, pcm))

    @property
    def seconds(self):
        return sum(len(p) for _, p in self.got) / RATE


def step(think, moment=""):
    return NS(think=think, moment=moment)


def until(ok, sec=3.0):
    end = time.monotonic() + sec
    while not ok() and time.monotonic() < end:
        time.sleep(0.02)
    return ok()


def test_a_step_lands_in_that_tasks_recording_with_no_page_open():
    mine, other, asked = Capture(), Capture(), []
    n = Narration({"r1": mine, "r2": other}.get, lambda text: asked.append(text) or wav(0.7), lambda: True)
    t = time.monotonic()
    n.begin("r1", 3, step("⟲ 帮用户找到了，用户名不动"))
    assert until(lambda: mine.seconds > 0.69) and not other.got
    assert asked == ["帮你找到了，用户名不动"] and mine.got[0][0] - t < 0.5
    mix = AudioMix(mine.got[0][0])
    for at, pcm in mine.got:
        mix.add(at, pcm)
    heard = np.abs(mix.take_until(int(0.65 * RATE))[int(0.1 * RATE):, 0])
    assert heard.reshape(-1, 240)[:100].max(1).min() > 10_000  # 段和段之间没有空档


def test_the_page_and_the_recording_share_one_line():
    cap, made = Capture(), []
    n = Narration(lambda _: cap, lambda text: made.append(text) or time.sleep(0.2) or wav(0.2), lambda: True)
    n.begin("r1", 1, step("找到了"))
    assert until(lambda: made)
    assert n.line("r1:1", lambda: made.append("又合成一遍") or b"") == wav(0.2) and made == ["找到了"]


def test_a_long_line_is_replaced_and_a_nearly_done_one_finishes():
    cap, sec = Capture(), {"很长": 8, "短的": 0.6, "最后": 0.3}
    n = Narration(lambda _: cap, lambda text: wav(sec[text]), lambda: True)
    n.begin("r1", 1, step("很长"))
    assert until(lambda: cap.got)
    n.begin("r1", 2, step("短的"))
    n_long = cap.seconds
    time.sleep(0.4)
    n.begin("r1", 3, step("最后"))
    time.sleep(1.4)
    assert 0.85 <= cap.seconds - n_long <= 1.4  # 长的马上换掉；短的念完了才念最后一句


def test_words_written_later_and_a_recording_opened_later_are_waited_for():
    caps, one, cap = {}, step(""), Capture()
    n = Narration(caps.get, lambda text: wav(0.2), lambda: True)
    n.begin("r1", 1, one)
    time.sleep(0.2)
    caps["r1"] = cap
    time.sleep(0.2)
    assert not cap.got
    one.think = "换个办法"
    assert until(lambda: cap.seconds > 0.19)


def test_silent_when_off_the_same_words_or_no_recording():
    cap, on, asked = Capture(), [False], []
    n = Narration(lambda r: cap if r == "r1" else None, lambda text: asked.append(text) or wav(0.2), lambda: on[0])
    n.begin("r1", 1, step("找到了"))
    time.sleep(0.3)
    assert not asked
    on[0] = True
    n.again()  # 中途打开：正在做的这一步念出来
    assert until(lambda: cap.seconds > 0.19)
    n.begin("r1", 2, step("找到了"))
    n.begin("r2", 1, step("没在录像"))
    time.sleep(0.4)
    assert asked == ["找到了"]


def test_turning_it_off_stops_the_line():
    cap, on = Capture(), [True]
    n = Narration(lambda _: cap, lambda text: wav(5), lambda: on[0])
    n.begin("r1", 1, step("很长"))
    assert until(lambda: cap.got)
    on[0] = False
    time.sleep(0.3)
    before = cap.seconds
    time.sleep(0.4)
    assert cap.seconds == before < 1


def test_the_end_of_a_task_waits_for_the_last_line():
    cap = Capture()
    n = Narration(lambda _: cap, lambda text: time.sleep(0.3) or wav(0.6), lambda: True)
    assert n.said_by("r1") is None  # 没念过：不用等
    n.begin("r1", 1, step("两张图都截好了"))
    time.sleep(0.1)  # 还在合成，事情就做完了
    said = n.said_by("r1")
    assert cap.seconds > 0.59 and abs(said - (cap.got[0][0] + 0.6)) < 0.05


def test_a_line_that_fails_is_skipped():
    def broken(text):
        raise RuntimeError
    cap = Capture()
    n = Narration(lambda _: cap, broken, lambda: True)
    n.begin("r1", 1, step("找到了"))
    time.sleep(0.3)
    assert not cap.got and n.line("r1:1", lambda: b"x") == b"x"  # 页面再要时重新合成


def test_speed_changes_length_not_pitch():
    for speed in (0.85, 1.2):
        got = stretch(tone(1.5), SRC, speed)
        assert abs(len(got) / SRC - 1.5 / speed) < 0.01
        mid = got[SRC // 5:SRC // 5 + SRC // 2]
        assert abs(np.argmax(np.abs(np.fft.rfft(mid * np.hanning(len(mid))))) * SRC / len(mid) - 440) < 4
        level = np.abs(mid[:len(mid) // 441 * 441]).reshape(-1, 441).max(1)
        assert level.min() > 0.4 and level.max() < 0.6


def phone_of(n):
    ear = Capture()
    n.phones.subscribe(ear.audio)
    return ear


def test_a_phone_watching_hears_it_without_a_recording():
    aloud, asked = ["r1"], []
    n = Narration(lambda _: None, lambda text: asked.append(text) or wav(0.3), lambda: False, aloud=lambda run: run in aloud)
    n.begin("r1", 1, step("没有手机在看"))
    time.sleep(0.2)
    assert not asked
    ear = phone_of(n)
    n.begin("r2", 1, step("看的不是这件"))
    n.begin("r1", 2, step("找到了"))
    assert until(lambda: ear.seconds > 0.29) and asked == ["找到了"]


def test_the_phone_and_the_recording_get_the_same_line_and_stop_apart():
    cap, aloud, asked = Capture(), [True], []
    n = Narration(lambda _: cap, lambda text: asked.append(text) or wav(1.2), lambda: True, aloud=lambda _: aloud[0])
    ear = phone_of(n)
    n.begin("r1", 1, step("找到了"))
    assert until(lambda: ear.got)
    aloud[0] = False  # 电脑上关了播报：手机停，录像照录
    assert until(lambda: cap.seconds > 1.19)
    assert ear.seconds < 0.7 and asked == ["找到了"]
