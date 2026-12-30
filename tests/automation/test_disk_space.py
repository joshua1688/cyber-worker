"""磁盘空间：快满的档位、下载放不下时停下。"""
import sys
import time

from cyber_worker.automation.media import disk
from cyber_worker.automation.media.download_queue import DownloadQueue

GB = disk.GB


def test_levels_and_room():
    assert disk.level(30 * GB) == "ok" and disk.level(18 * GB) == "low" and disk.level(4 * GB) == "full"
    assert disk.fits(2 * GB, 4 * GB) and not disk.fits(int(3.5 * GB), 4 * GB)  # 下完还要留 RESERVE


def test_usage_of_a_folder_not_made_yet(tmp_path):
    left, total = disk.usage(tmp_path / "videos" / "还没建")
    assert 0 < left <= total


def _fake(tmp_path, total):
    fake = tmp_path / "fake_fetch.py"
    fake.write_text(
        "import json, sys, time\n"
        "say = lambda **kw: print('@cw ' + json.dumps(kw), flush=True)\n"
        f"say(progress={{'got': 0, 'total': {total}}}); time.sleep(30)\n")
    return [sys.executable, str(fake)]


def _wait(q):
    deadline = time.monotonic() + 10
    while any(i["status"] in ("queued", "running") for i in q.snapshot()) and time.monotonic() < deadline:
        time.sleep(0.05)
    return q.snapshot()[0]


def test_download_stops_when_the_disk_cannot_hold_it(tmp_path):
    q = DownloadQueue(tmp_path, cmd=_fake(tmp_path, 10 * GB), free_space=lambda _p: 2 * GB)
    q.add(["https://x/big.mp4"])
    t0 = time.monotonic()
    got = _wait(q)
    assert time.monotonic() - t0 < 8  # 一知道多大就停，不等它下完
    assert got["status"] == "failed" and got["nospace"] == 10 * GB and got["free"] == 2 * GB and "放不下" in got["error"]


def test_download_goes_on_when_it_fits(tmp_path):
    q = DownloadQueue(tmp_path, cmd=_fake(tmp_path, 1 * GB), free_space=lambda _p: 50 * GB)
    q.add(["https://x/ok.mp4"])
    time.sleep(1.0)
    assert q.snapshot()[0]["status"] == "running" and not q.snapshot()[0]["nospace"]
    q.stop()
