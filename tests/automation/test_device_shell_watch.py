"""投屏还开着，外壳小进程却退出了：补开一个；投屏关了就不再开。"""
import subprocess
import sys
import time

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.automation.io.mac import device_shell as ds


def wait_for(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not check():
        time.sleep(0.01)
    return check()


@pytest.fixture
def shells(monkeypatch, tmp_path):
    started: list[subprocess.Popen] = []

    def serve(*_a):
        started.append(subprocess.Popen(["sleep", "30"]))
        return started[-1]

    monkeypatch.setattr(ds, "_serve", serve)
    monkeypatch.setattr(ds, "_STARTED", {})
    monkeypatch.setattr(ds, "RESTART_WAIT", 0.01)
    monkeypatch.setattr(ds, "_pid_file", lambda pid: tmp_path / str(pid))
    yield started
    monkeypatch.setattr(ds, "alive", lambda pid: False)
    for p in started:
        p.kill()
        p.wait()
    wait_for(lambda: not ds._STARTED)


def test_a_shell_that_quits_is_started_again_while_the_mirror_lives(shells, monkeypatch):
    monkeypatch.setattr(ds, "alive", lambda pid: True)
    first = subprocess.Popen(["true"])
    ds._supervise(77, lambda: ds._serve(), first)
    assert wait_for(lambda: len(shells) == 1 and ds._STARTED.get(77) is shells[0])
    ds.ensure(77, (1080, 2400), "手机")
    assert len(shells) == 1  # 已经套着，不再多开


def test_the_shell_is_not_started_again_after_the_mirror_closed(shells, monkeypatch):
    monkeypatch.setattr(ds, "alive", lambda pid: False)
    ds._supervise(78, lambda: ds._serve(), subprocess.Popen(["true"]))
    assert wait_for(lambda: 78 not in ds._STARTED) and shells == []


def test_a_shell_that_keeps_quitting_is_given_up(shells, monkeypatch):
    monkeypatch.setattr(ds, "alive", lambda pid: True)
    runs: list = []

    def quits():
        runs.append(1)
        return subprocess.Popen(["true"])

    ds._supervise(79, quits)
    assert wait_for(lambda: 79 not in ds._STARTED)
    assert len(runs) == ds.RESTARTS + 1
