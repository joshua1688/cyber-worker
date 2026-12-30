"""夜间免打扰：时段怎么算，哪些地方跟着不出声。"""
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from cyber_worker.automation import program_audio
from cyber_worker.automation.io.android import media, mirror
from cyber_worker.automation.io.sounds import TeeSound
from cyber_worker.automation.listen import ListenError
from cyber_worker.automation.program_mute import RETRY, ProgramMute
from cyber_worker.engine.quiet_hours import QuietHours
from cyber_worker.studio.wiring.quiet_hours import QuietWatch, workflow_pids


def at(clock: str, start="23:00", end="08:00", on=True) -> QuietHours:
    s = SimpleNamespace(quiet_hours=on, quiet_from=start, quiet_to=end)
    return QuietHours(lambda: s, clock=lambda: datetime.fromisoformat(f"2026-12-25 {clock}"))


@pytest.mark.parametrize(("clock", "quiet"), [("22:59", False), ("23:00", True), ("00:30", True), ("07:59", True),
                                              ("08:00", False), ("12:00", False)])
def test_the_period_runs_over_midnight(clock, quiet):
    assert at(clock).active() is quiet
    assert at(clock).until() == ("08:00" if quiet else "")


def test_same_day_period_whole_day_and_switched_off():
    assert at("13:00", "12:00", "14:00").active() and not at("14:00", "12:00", "14:00").active()
    assert at("15:00", "09:00", "09:00").active()
    assert not at("00:30", on=False).active()


def test_operation_sounds_stay_in_the_recording_but_not_in_the_speaker():
    aloud, recorded, quiet = [], [], [True]
    inner = SimpleNamespace(play=lambda kind, **kw: aloud.append(kind), close=lambda: None)
    sound = TeeSound(inner, lambda when, pcm: recorded.append(np.abs(pcm).max()), silent=lambda: quiet[0])
    sound.play("click")
    assert aloud == [] and recorded[0] > 0
    quiet[0] = False
    sound.play("click")
    assert aloud == ["click"]


class Tap:
    def __init__(self, pids, ok=True):
        self.pids, self.ok, self.ended, self.stopped, self.error = set(pids), ok, False, False, "没权限"

    def start(self):
        return self.ok

    def follow(self, pids):
        self.pids = set(pids)

    def stop(self):
        self.stopped = True


def test_programs_are_muted_while_quiet_and_come_back_after():
    taps = []

    def open_tap(_helper, pids):
        taps.append(Tap(pids))
        return taps[-1]

    quiet, told, pids = at("23:30"), [], {1}
    watch = QuietWatch(quiet, ProgramMute(lambda: "app", open_tap), lambda: set(pids), lambda: told.append(1))
    watch.check()
    pids.add(2)
    watch.check()
    assert len(taps) == 1 and taps[0].pids == {1, 2} and told == []
    taps[0].ended = True   # 辅助程序自己退了：重新开一条
    watch.check()
    assert len(taps) == 2 and not taps[1].stopped
    quiet._clock = lambda: datetime(2026, 12, 26, 8, 0)
    watch.check()
    assert taps[1].stopped and told == [1]


def test_a_mute_that_would_not_start_is_not_retried_every_tick():
    now, tries = [0.0], []

    def open_tap(_helper, pids):
        tries.append(pids)
        return Tap(pids, ok=False)

    mute = ProgramMute(lambda: "app", open_tap, clock=lambda: now[0])
    mute.apply({1})
    mute.apply({1})
    assert len(tries) == 1
    now[0] = RETRY
    mute.apply({1})
    assert len(tries) == 2


def test_a_voice_message_is_never_played_aloud_while_quiet(monkeypatch):
    """只录不放那条路走不通：平时可以从喇叭放出来听，免打扰时不行，并说清楚怎么办。"""
    monkeypatch.setattr(program_audio.sys, "platform", "darwin")
    monkeypatch.setattr(program_audio, "helper", None)
    monkeypatch.setattr(program_audio, "quiet_until", lambda: "08:00")
    with pytest.raises(ListenError, match="08:00 以后再听"):
        program_audio.start(1, lambda *_: None, aloud=True)


PLAYING = "state=PlaybackState {state=PLAYING(3), position=1}"


class Phone:
    """假设备：playing 时媒体会话报正在放，收到暂停就停。"""
    def __init__(self, playing):
        self.playing, self.paused = playing, 0

    def shell(self, command, **_):
        if "dispatch pause" in command:
            self.playing, self.paused = False, self.paused + 1
        return PLAYING if self.playing else "state=PlaybackState {state=PAUSED(2), position=1}"


def test_playing_is_read_from_old_and_new_systems():
    assert media.is_playing(Phone(True)) and not media.is_playing(Phone(False))
    old = SimpleNamespace(shell=lambda *_, **__: "state=PlaybackState {state=3, position=0}")
    assert media.is_playing(old)


@pytest.mark.parametrize(("until", "silent_before", "pauses"), [("08:00", True, 1), ("", True, 0), ("08:00", False, 0)])
def test_what_the_assistant_played_on_a_phone_stops_when_its_screen_goes_back(monkeypatch, until, silent_before, pauses):
    """收回投屏后声音回到手机喇叭：免打扰时先暂停；用户自己本来就在放的不碰。"""
    monkeypatch.setattr(program_audio, "quiet_until", lambda: until)
    phone, sent = Phone(True), []
    proc = SimpleNamespace(poll=lambda: None, send_signal=lambda s: sent.append(phone.playing))
    monkeypatch.setattr(mirror, "_OWN", {7: proc})
    monkeypatch.setattr(mirror, "_QUIET_BEFORE", {7: phone} if silent_before else {})
    monkeypatch.setattr(mirror, "_left_open", set)
    assert mirror.own_pids() == {7}
    mirror.stop(7)
    assert phone.paused == pauses and sent == [not pauses]


def test_a_running_workflow_says_which_program_it_works_on(monkeypatch):
    monkeypatch.setattr(program_audio, "owner_pid", {5: 77}.get)
    assert workflow_pids(SimpleNamespace(window=SimpleNamespace(handle=5))) == {77}
    assert workflow_pids(SimpleNamespace(window=None)) == set()


@pytest.mark.parametrize("found", ["/kit/scrcpy", "kit/scrcpy"])
def test_a_mirror_opened_before_the_studio_restarted_is_still_ours(monkeypatch, found):
    """重启后内存里不记得了，照命令行认（数据文件夹写的是相对路径时也认得出）；用户自己开的投屏不算。"""
    monkeypatch.chdir("/")
    flags = " ".join(mirror.FLAGS)
    listed = f" 41 /kit/scrcpy -s AB {flags} --window-title 手机\n 42 /opt/scrcpy -s AB {flags}\n 43 /kit/scrcpy -s AB\n"
    monkeypatch.setattr(mirror, "_OWN", {})
    monkeypatch.setattr(mirror, "_seen_open", (float("-inf"), set()))
    monkeypatch.setattr(mirror.shutil, "which", lambda _: found)
    monkeypatch.setattr(mirror.subprocess, "run", lambda *_, **__: SimpleNamespace(stdout=listed))
    assert mirror.own_pids() == {41}
