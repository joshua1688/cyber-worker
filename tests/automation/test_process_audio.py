"""按程序抓声音：没有声音传过来时，停止要马上返回，读的线程自己退出。"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from cyber_worker.automation.io.mac import process_audio


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="需要命名管道")
def test_stop_returns_at_once_when_no_sound_comes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = tmp_path / "tap.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    held: list[int] = []

    def fake_open(cmd: list[str], **_: object) -> None:
        fifo = cmd[-2]

        def helper() -> None:   # 辅助程序：报到后一直不写声音，也不关管道
            fd = os.open(fifo, os.O_WRONLY)
            os.write(fd, b'{"rate": 48000}\n')
            held.append(fd)

        threading.Thread(target=helper, daemon=True).start()

    monkeypatch.setattr(process_audio.subprocess, "run", fake_open)
    tap = process_audio.ProcessAudioTap(app, 123, lambda at, pcm: None)
    assert tap.start(), tap.error
    reader = next(t for t in threading.enumerate() if t.name == "process-audio")
    began = time.monotonic()
    tap.stop()
    assert time.monotonic() - began < 0.2
    reader.join(process_audio.POLL * 3)
    assert not reader.is_alive()
    for fd in held:
        os.close(fd)
