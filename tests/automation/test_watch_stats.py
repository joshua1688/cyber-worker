"""观看数据：看过几次、看完几次、多久、喜爱程度；同一次播放重复报不重复算。"""
import datetime as dt

import pytest

from cyber_worker.automation.broadcast import retention
from cyber_worker.automation.media import watch_stats


def see(file, session, media, position, length=100.0, at=1, rate=1.0, day=1):
    return watch_stats.record(file, session, seconds=media / rate, media_seconds=media, position=position, length=length,
                              at_ms=at, device="computer", now=dt.datetime(2026, 12, day, 9, 0))


def test_one_viewing_reported_many_times_counts_once(tmp_path):
    f = tmp_path / "watch.json"
    for n, sec in enumerate((4, 30, 60, 100)):
        got = see(f, "a", sec, sec, at=n)
    assert (got["plays"], got["finishes"], got["skips"], got["seconds"]) == (1, 1, 0, 100)
    got = see(f, "a", 30, 30, at=9)  # 先发的后到：不倒退
    assert got["seconds"] == 100 and got["position"]["t"] == 100
    got = see(f, "b", 40, 40, at=10, rate=2, day=3)
    assert (got["plays"], got["finishes"], got["seconds"], got["media_seconds"]) == (2, 1, 120, 140)
    assert got["first"][:10] == "2026-12-01" and got["last"][:10] == "2026-12-03"
    assert got["position"] == {"t": 40, "d": 40 + 60, "at": 10, "done": False}


def test_opened_and_closed_at_once_is_a_skip_not_a_play(tmp_path):
    f = tmp_path / "watch.json"
    got = see(f, "a", 3, 99)  # 拖到末尾看两眼：不算看完
    assert (got["plays"], got["finishes"], got["skips"]) == (0, 0, 1)
    assert watch_stats.summary(f, 100)["liking"] == 0


def test_a_video_shorter_than_ten_seconds_can_still_be_watched(tmp_path):
    got = see(tmp_path / "watch.json", "a", 5.7, 6, length=6)
    assert (got["plays"], got["finishes"]) == (1, 1)


def test_totals_survive_when_old_sessions_are_dropped(tmp_path):
    f = tmp_path / "watch.json"
    for n in range(watch_stats.SESSIONS_MAX + 5):
        got = see(f, f"s{n}", 20, 20, at=n)
    assert got["plays"] == watch_stats.SESSIONS_MAX + 5 and len(got["sessions"]) == watch_stats.SESSIONS_MAX


def test_liking_follows_times_through_not_sittings():
    def of(plays, media, skips=0):
        return watch_stats.liking({"plays": plays, "skips": skips, "media_seconds": media}, 100)
    assert of(1, 100) == of(5, 100) == 50  # 一口气看完和分五次看完一样
    assert of(3, 300) == 88 and of(1, 100, skips=1) == 25
    assert watch_stats.liking({}, 100) is None


def test_an_older_position_never_replaces_a_newer_one(tmp_path):
    f = tmp_path / "watch.json"
    assert watch_stats.import_position(f, 50, 100, 5)
    assert not watch_stats.import_position(f, 20, 100, 4)
    got = watch_stats.summary(f, 100)
    assert (got["t"], got["plays"], got["liking"]) == (50, 0, None) and watch_stats.describe(got) == ""


def test_a_series_adds_up(tmp_path):
    see(tmp_path / "a", "x", 100, 100)
    see(tmp_path / "b", "y", 100, 100, day=2)
    parts = [watch_stats.summary(tmp_path / n, 100) for n in ("a", "b", "c")]
    got = watch_stats.combine(parts, 200)
    assert (got["plays"], got["finishes"], got["seconds"], got["liking"]) == (2, 2, 200, 50)
    assert got["last"][:10] == "2026-12-02"
    assert "看过 2 次，看完 2 次" in watch_stats.describe(got)


@pytest.mark.parametrize("name", ["一局.mp4"])
def test_recordings_keep_theirs_beside_them_and_lose_it_with_them(tmp_path, name):
    video = tmp_path / "2026-12-01" / name
    video.parent.mkdir()
    for f in (video, video.with_suffix(".json"), watch_stats.file_of(video, recording=True)):
        f.write_text("{}")
    retention.prune(tmp_path, 0)
    assert not video.parent.exists()
