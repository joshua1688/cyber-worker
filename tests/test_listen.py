"""听语音：录到声音停（automation/listen）、重采样（infra/speech/service）、助手的 listen 工具。"""
import numpy as np

from cyber_worker.automation.listen import RATE, record
from cyber_worker.engine.planner.situation import Decision
from cyber_worker.engine.ports.speech import Segment
from cyber_worker.infra.speech.service import resample

TONE = (np.sin(np.arange(RATE // 10) / 10) * 0.3).astype(np.float32)  # 0.1 秒的声音
HUSH = np.zeros(RATE // 10, np.float32)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def play(sound, after=0):
    """假的按应用抓声音：每过 0.1 秒（sleep）送出下一段；sound 里 1 = 有声音、0 = 安静；after 段以后才开始放。"""
    clock, cb, stopped, i = Clock(), [], [], [0]

    def tap(on_audio):
        cb.append(on_audio)
        return type("Tap", (), {"stop": lambda self: stopped.append(1)})()

    def sleep(_):
        k = i[0] - after
        part = TONE if 0 <= k < len(sound) and sound[k] else HUSH
        cb[0](clock.t, part)
        clock.t += 0.1
        i[0] += 1

    return tap, sleep, clock, stopped


def test_stops_after_the_sound_ends():
    tap, sleep, clock, stopped = play([1] * 20, after=5)
    heard = record(tap, lambda: None, clock=clock, sleep=sleep)
    assert heard.started and not heard.cut and stopped
    assert 2.0 <= heard.seconds <= 2.7  # 2 秒的声音，头尾各留一点
    assert clock.t < 5 + 20 * 0.1 + 2  # 安静一会儿就停，不等到最长


def test_pause_inside_speech_keeps_listening():
    tap, sleep, clock, _ = play([1] * 10 + [0] * 5 + [1] * 10)
    heard = record(tap, lambda: None, clock=clock, sleep=sleep)
    assert heard.seconds >= 2.5  # 中间半秒的停顿不算放完


def test_nothing_heard():
    tap, sleep, clock, stopped = play([])
    heard = record(tap, lambda: None, clock=clock, sleep=sleep)
    assert not heard.started and heard.seconds == 0 and stopped


def test_too_long_is_cut():
    tap, sleep, clock, _ = play([1] * 1000)
    heard = record(tap, lambda: None, clock=clock, sleep=sleep, max_seconds=3)
    assert heard.started and heard.cut


def test_resample_to_16k():
    assert len(resample(np.zeros(48_000, np.float32), 48_000, 16_000)) == 16_000


class FakeSpeech:
    def __init__(self, ready=True):
        self.ready, self.got = ready, None

    def available(self):
        return self.ready

    def transcribe(self, samples, rate):
        self.got = (len(samples), rate)
        return [Segment(0, 1, "周日回家吃饭吗？"), Segment(1, 2, "")]


class FakeDriver:
    def __init__(self):
        self.clicked = []

    def pid(self):
        return 42

    def rect(self, ref):
        return (100, 100, 60, 30)

    def click(self, ref):
        self.clicked.append(ref)

    def elements(self):
        return [("e7", "语音 3秒")]


def _runner(speech, sound):
    from cyber_worker.automation.live import LiveRunner, Run
    r, run = LiveRunner(None), Run("r1", "听一下妈妈的语音")
    r.speech = speech
    tap, sleep, clock, _ = play(sound)
    r.audio_tap = lambda pid, cb: tap(cb)
    import cyber_worker.automation.agent.tools.listen as mod
    real = mod.record
    mod.record = lambda start, act, check: real(start, act, check=check, clock=clock, sleep=sleep)
    return r, run, mod, real


def test_tool_clicks_listens_and_fences_the_words():
    speech = FakeSpeech()
    r, run, mod, real = _runner(speech, [1] * 15)
    driver = FakeDriver()
    try:
        out = r._listen(run, Decision("听听说了啥", "listen", {"target": "e7"}), driver, (0, 0, 1920, 1080))
    finally:
        mod.record = real
    assert driver.clicked == ["e7"] and speech.got[1] == RATE
    assert "周日回家吃饭吗" in out and "语音 3秒" in out
    assert run.steps[-1].hit and not run.steps[-1].failed


def test_tool_without_model_says_so_and_does_not_click():
    r, run, mod, real = _runner(FakeSpeech(ready=False), [1] * 5)
    driver = FakeDriver()
    try:
        out = r._listen(run, Decision("听", "listen", {"target": "e7"}), driver, (0, 0, 1920, 1080))
    finally:
        mod.record = real
    assert "还没下载" in out and not driver.clicked and run.steps[-1].failed


def test_tool_heard_nothing():
    r, run, mod, real = _runner(FakeSpeech(), [])
    try:
        out = r._listen(run, Decision("听", "listen", {"target": "e7"}), FakeDriver(), (0, 0, 1920, 1080))
    finally:
        mod.record = real
    assert "没听到声音" in out and run.steps[-1].failed
