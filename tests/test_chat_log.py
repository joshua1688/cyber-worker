"""聊天记录落盘：重启后记录、最近几轮都在，先后不变；做到一半的事变成一句提醒；文件坏了当没有。"""

from cyber_worker.flow.agent.chat_log import ChatLog


def test_round_trip_keeps_order_and_history(tmp_path):
    log = ChatLog(tmp_path / "chat.json")
    log.save([{"kind": "reach", "text": "早", "at": 10.0}, {"kind": "run", "run": {"id": "r"}, "at": 20.0, "end": 30.0}],
             [("算一下", "等于 3")], [])
    got, history = log.load()
    assert [e["kind"] for e in got] == ["reach", "run"]
    assert got[0]["at"] < got[1]["at"] < got[1]["end"]
    assert history == [("算一下", "等于 3")]


def test_cut_off_task_becomes_a_note(tmp_path):
    log = ChatLog(tmp_path / "chat.json")
    log.save([], [], [{"id": "r1", "text": "把那个视频剪一下"}])
    got, history = log.load()
    assert got[-1]["kind"] == "reach" and "把那个视频剪一下" in got[-1]["text"]
    assert history[-1][0] == "" and "没做完" in history[-1][1]


def test_broken_file_is_empty(tmp_path):
    (tmp_path / "chat.json").write_text("{坏的", encoding="utf-8")
    assert ChatLog(tmp_path / "chat.json").load() == ([], [])
    assert ChatLog(tmp_path / "没有.json").load() == ([], [])


def _runner(tmp_path):
    from live_fakes import FakeLibrary, FakeTarget, runner
    r, _ = runner(FakeTarget(), FakeLibrary())
    r.chat_log = ChatLog(tmp_path / "chat.json")
    return r


def test_clear_chat_empties_window_history_and_file(tmp_path):
    r = _runner(tmp_path)
    r._keep({"kind": "reach", "text": "早"})
    r._history = [("", "早")]
    assert r.clear_chat()
    assert r.transcript() == [] and r._history == []
    assert ChatLog(tmp_path / "chat.json").load() == ([], [])


def test_clear_undo_puts_back_before_new_words(tmp_path):
    r = _runner(tmp_path)
    r._keep({"kind": "reach", "text": "早"}, at=1.0)
    r._history = [("", "早")]
    r.clear_chat()
    r._keep({"kind": "reach", "text": "又来了"}, at=2.0)
    r._history = [("", "又来了")]
    assert r.clear_undo()
    assert [e["text"] for e in r.transcript()] == ["早", "又来了"]
    assert r._history == [("", "早"), ("", "又来了")]
    assert not r.clear_undo()  # 只能撤一次


def test_clear_chat_waits_while_busy(tmp_path):
    r = _runner(tmp_path)
    r._keep({"kind": "reach", "text": "早"})
    r._queued = [("还有一句", "")]
    assert not r.clear_chat()
    assert len(r.transcript()) == 1
