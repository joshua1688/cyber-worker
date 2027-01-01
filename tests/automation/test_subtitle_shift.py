"""字幕整段挪时间：每一条都挪到，字和写法不变。"""
import pytest

from cyber_worker.automation import subtitle_shift as sub
from cyber_worker.engine.planner.situation import Rejected
from cyber_worker.engine.planner.tools import read

SRT = "1\n00:09:58,000 --> 00:10:01,500\n甲\n\n2\n00:10:00,000 --> 00:10:02,900\n乙 10:30\n"


def test_only_the_named_part_moves():
    new, changed = sub.shifted(SRT, ".srt", sub.moves_of([{"from": "0:10:00", "by": -1.8}]))
    assert new == SRT.replace("00:10:00,000 --> 00:10:02,900", "00:09:58,200 --> 00:10:01,100")
    assert changed == [("00:10:00,000", "00:09:58,200")]


def test_each_format_keeps_its_own_way_of_writing_time():
    whole = sub.moves_of([{"by": 2.5}])
    vtt = sub.shifted("WEBVTT\n\n59:58.900 --> 59:59.000 align:start\n甲", ".vtt", whole)[0]
    assert vtt.splitlines()[2] == "60:01.400 --> 60:01.500 align:start"
    line = "Dialogue: 0,0:00:01.25,0:00:03.00,Default,,0,0,0,,到 0:00:01.25 为止"
    assert sub.shifted(line, ".ass", whole)[0] == "Dialogue: 0,0:00:03.75,0:00:05.50,Default,,0,0,0,,到 0:00:01.25 为止"
    assert sub.shifted("[ti:歌]\n[00:12.30][01:02.00]词", ".lrc", whole)[0] == "[ti:歌]\n[00:14.80][01:04.50]词"
    early = sub.shifted("1\n00:00:01,000 --> 00:00:03,000\n甲", ".srt", sub.moves_of([{"by": -2}]))[0]
    assert early.splitlines()[1] == "00:00:00,000 --> 00:00:01,000"


def test_a_new_file_is_written_and_the_old_one_stays(tmp_path):
    a, b = tmp_path / "a.srt", tmp_path / "b.srt"
    a.write_bytes(SRT.replace("\n", "\r\n").encode("gb18030"))
    before = a.read_bytes()
    assert "一共 2 条，挪了 2 条" in sub.save(a, b, [{"by": 1}])
    assert a.read_bytes() == before and "00:10:01,000 --> 00:10:03,900\r\n乙" in b.read_bytes().decode("gb18030")
    with pytest.raises(ValueError, match="一条都没挪"):
        sub.save(a, tmp_path / "c.srt", [{"from": "1:00:00", "by": 1}])
    assert not (tmp_path / "c.srt").exists()
    with pytest.raises(ValueError, match="时:分:秒"):
        sub.moves_of([{"from": "十分钟", "by": 1}])


def test_the_form_asks_for_seconds_and_only_takes_subtitles():
    assert read._save_form("save_file", {"from": "/a/片.srt", "shift": [{"by": -1.8}]}, None)["name"] == "片.srt"
    for wrong in ({"from": "/a/片.txt", "shift": [{"by": 1}]}, {"from": "/a/片.srt", "shift": [{"by": "一秒"}]},
                  {"from": "/a/片.srt", "shift": [{"by": 1}], "replace": [{"old": "a", "new": "b"}]}):
        with pytest.raises(Rejected):
            read._save_form("save_file", wrong, None)
