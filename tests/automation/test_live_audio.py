"""网页听直播的声音：混音交出来是连续的、安静时不发；没在录像时有人来听才开始收程序的声音。"""
import numpy as np

from cyber_worker.automation.broadcast.audio import RATE, AudioBus
from cyber_worker.automation.broadcast.listen import DELAY, QUIET_TAIL, LiveAudio


def test_live_audio_hands_out_what_was_pushed_and_stays_silent_when_quiet():
    now = [100.0]
    bus = AudioBus()
    audio = LiveAudio(bus, lambda: ("", {}), lambda: False, clock=lambda: now[0])
    audio.start()
    assert bus.active
    now[0] += 1
    assert audio.take() == b""                                   # 一直没声音：不发
    bus.push(now[0], np.full((RATE // 10, 2), 1000, np.int16))   # 0.1 秒
    now[0] += DELAY + 0.1
    got = np.frombuffer(audio.take(), np.int16).reshape(-1, 2)
    assert (got == 1000).sum() >= RATE // 10 * 2 - 4 and len(got) >= RATE // 10
    now[0] += 0.1
    tail = audio.take()
    assert tail and not np.any(np.frombuffer(tail, np.int16))    # 刚停：接着送静音，不断开
    now[0] += QUIET_TAIL + 0.1
    assert audio.take() == b""
    audio.stop()
    assert not bus.active


def test_the_narration_is_mixed_in_and_let_go():
    now, bus, speech = [100.0], AudioBus(), AudioBus()
    audio = LiveAudio(bus, lambda: ("", {}), lambda: False, speech, clock=lambda: now[0])
    audio.start()
    for one in (bus, speech):
        one.push(now[0], np.full((RATE // 10, 2), 1000, np.int16))
    now[0] += DELAY + 0.1
    assert np.frombuffer(audio.take(), np.int16).max() == 2000
    audio.stop()
    assert not bus.active and not speech.active


def test_it_knows_when_someone_is_speaking_and_program_sounds_do_not_count():
    now, bus, speech = [100.0], AudioBus(), AudioBus()
    audio = LiveAudio(bus, lambda: ("", {}), lambda: False, speech, clock=lambda: now[0])
    audio.start()
    bus.push(now[0], np.full((RATE, 2), 1000, np.int16))
    now[0] += DELAY + 0.05
    assert not audio.speaking
    for i in range(5):  # 一小段一小段来：中间不闪
        speech.push(now[0] + i * 0.2, np.full((RATE // 5, 2), 1000, np.int16))
    seen = []
    for _ in range(30):
        now[0] += 0.05
        seen.append(audio.speaking)
    first, last = seen.index(True), len(seen) - seen[::-1].index(True)
    assert all(seen[first:last]) and 18 <= last - first <= 25 and not seen[-1]
    audio.stop()
