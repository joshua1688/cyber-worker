"""聊天记录落盘：全部存在库里，重启后记录、最近几轮都在，先后不变；按页往上翻；清空能撤销；旧文件搬进来。"""

import json
import os
import time

from cyber_worker.automation.agent.chat_log import ChatLog, stamped
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.transcript_store import SqliteTranscriptStore


def _store():
    return SqliteTranscriptStore(connect(":memory:"))


def _runner(store=None):
    from live_fakes import FakeLibrary, FakeTarget, runner
    r, _ = runner(FakeTarget(), FakeLibrary())
    r.chat_log = ChatLog(store or _store())
    return r


def _say(r, n, start=0):
    now = time.monotonic()
    for i in range(start, start + n):
        r._keep({"kind": "reach", "text": str(i)}, at=now - 10_000 + i)


def _texts(items):
    return [e["text"] for e in items]


def test_round_trip_keeps_order_times_and_history():
    store = _store()
    now = time.monotonic()
    ChatLog(store).save([stamped({"kind": "reach", "text": "早"}, now - 60),
                         stamped({"kind": "run", "run": {"id": "r"}, "end": now - 20}, now - 30)], [("算一下", "等于 3")], [])
    got, history = ChatLog(store).load()
    assert [e["kind"] for e in got] == ["reach", "run"]
    assert got[0]["at"] < got[1]["at"] < got[1]["end"]
    assert abs(got[0]["when"] - (time.time() - 60)) < 1 and abs(got[1]["end"] - got[1]["at"] - 10) < 0.1
    assert history == [("算一下", "等于 3")]


def test_cut_off_task_becomes_a_note():
    store = _store()
    ChatLog(store).save([], [], [{"id": "r1", "text": "把那个视频剪一下"}])
    got, history = ChatLog(store).load()
    assert got[-1]["kind"] == "reach" and "把那个视频剪一下" in got[-1]["text"]
    assert history[-1][0] == "" and "没做完" in history[-1][1]


def test_everything_is_kept_and_paged_upwards():
    r = _runner()
    _say(r, 250)
    assert len(r.transcript()) == 200  # 内存里只放最近的
    items, more = r.transcript_page()
    assert _texts(items) == [str(i) for i in range(220, 250)] and more
    seen = _texts(items)
    while more:
        items, more = r.transcript_page(items[0]["id"])
        seen = _texts(items) + seen
    assert seen == [str(i) for i in range(250)]


def test_a_full_last_page_says_there_is_no_more():
    r = _runner()
    _say(r, 30)
    assert not r.transcript_page()[1]
    _say(r, 30, 30)
    items, more = r.transcript_page()
    assert more and not r.transcript_page(items[0]["id"])[1]


def test_clear_empties_everything_and_undo_puts_it_all_back():
    store = _store()
    r = _runner(store)
    _say(r, 250)
    r._history = [("", "早")]
    oldest = store.page(limit=1000)[40].id
    assert r.clear_chat()
    assert r.transcript() == [] and r._history == [] and r.transcript_page(oldest) == ([], False)
    r._keep({"kind": "reach", "text": "又来了"})
    r._history = [("", "又来了")]
    assert r.clear_undo()
    assert _texts(r.transcript())[-2:] == ["249", "又来了"] and len(store.page(limit=1000)) == 251
    assert r._history == [("", "早"), ("", "又来了")]
    assert not r.clear_undo()  # 只能撤一次


def test_cleared_records_are_deleted_for_good_on_restart():
    store = _store()
    r = _runner(store)
    _say(r, 3)
    r.clear_chat()
    assert ChatLog(store).load() == ([], [])
    store.undo_clear()
    assert store.page() == []


def test_clear_chat_waits_while_busy():
    r = _runner()
    r._keep({"kind": "reach", "text": "早"})
    r._queued = [("还有一句", "")]
    assert not r.clear_chat()
    assert len(r.transcript()) == 1


def test_cards_that_left_memory_can_still_be_changed():
    store = _store()
    r = _runner(store)
    r._keep({"kind": "run", "run": {"id": "r1", "text": "改主题", "cards": [{"id": "c1", "kind": "settings"}]}},
            at=time.monotonic() - 20_000)
    _say(r, 200)
    assert all(e["kind"] == "reach" for e in r.transcript())
    r.mark_card("c1", undone=True)
    assert json.loads(store.page(limit=1000)[0].data)["run"]["cards"][0]["undone"] is True


def test_the_old_file_moves_into_the_database_once(tmp_path):
    f = tmp_path / "chat.json"
    f.write_text(json.dumps({"version": 1, "mono": 1000.0, "active": [], "history": [["你好", "在"]],
                             "transcript": [{"kind": "reach", "text": "早", "at": 400.0}]}), encoding="utf-8")
    os.utime(f, (time.time() - 3600, time.time() - 3600))
    store = _store()
    got, history = ChatLog(store, f).load()
    assert _texts(got) == ["早"] and abs(got[0]["when"] - (time.time() - 4200)) < 2
    assert history == [("你好", "在")] and not f.exists()
    assert _texts(ChatLog(store, f).load()[0]) == ["早"]


def test_a_broken_old_file_is_left_alone(tmp_path):
    f = tmp_path / "chat.json"
    f.write_text("{坏的", encoding="utf-8")
    assert ChatLog(_store(), f).load() == ([], []) and f.exists()


def test_jumping_to_a_quote_fetches_everything_from_it_up_to_the_page():
    r = _runner()
    _say(r, 10)
    r._keep({"kind": "run", "run": {"id": "a", "text": "查一下", "steps": [{"think": "只在想法里"}],
                                    "result": "**结果**：查到了，\n- [唐昊](https://a.b)出手"}}, at=time.monotonic() - 9_989.5)
    _say(r, 240, 11)
    asked = "（引用助手说的：「结果：查到了， 唐昊出手」）是哪集"
    r._keep({"kind": "run", "run": {"id": "b", "text": asked}}, at=time.monotonic() - 9_000)
    oldest = r.transcript_page()[0][0]["id"]
    items, more = r.transcript_until_quote(oldest, "结果：查到了， 唐昊出手")
    assert items[3]["run"]["id"] == "a" and more  # 上面再带三条
    first = int(r.transcript_page()[0][0]["text"])
    assert items[-1]["text"] == str(first - 1)  # 一直接到页面上最早那条，中间不缺
    assert r.transcript_until_quote(oldest, "只在想法里") is None
    assert r.transcript_until_quote(oldest, "没说过") is None
    assert r.transcript_until_quote(oldest, "……") is None


def test_jumping_to_a_quote_finds_words_on_a_result_card():
    r = _runner()
    rows = [{"text": "两居，近地铁", "title": "第一套", "small": "3200 元"},
            {"text": "一居，带阳台", "title": "第二套", "small": "2800 元"}]
    r._keep({"kind": "run", "run": {"id": "a", "text": "找房子", "result": "找到两套", "cards": [
        {"kind": "show", "view": "list", "heading": "租房", "rows": rows}]}}, at=time.monotonic() - 9_990)
    _say(r, 240, 11)
    oldest = r.transcript_page()[0][0]["id"]
    # 一条、选中的几个字、整张（截断了）
    for words in ("第二套 一居，带阳台 2800 元", "带阳台", "租房 第一套 两居，近地铁 3200 元 第二套 一居，…"):
        items, _ = r.transcript_until_quote(oldest, words)
        assert items[0]["run"]["id"] == "a", words
    assert r.transcript_until_quote(oldest, "第二套 三居，带花园，能养狗 9900 元") is None


def test_cut_off_small_talk_is_not_called_unfinished_work():
    store = _store()
    ChatLog(store).save([], [], [{"id": "r1", "text": "哈哈哈哈", "task": False}])
    got, _ = ChatLog(store).load()
    assert "哈哈哈哈" in got[-1]["text"] and "做到一半" not in got[-1]["text"]


def test_days_with_chat_point_at_the_first_entry_of_each_day_and_skip_a_kind():
    def at(day, hour):
        return time.monotonic() - (time.time() - time.mktime((2026, 12, day, hour, 0, 0, 0, 0, -1)))
    rows = [("x", "chat_shot", 23, 8), ("a", "reach", 23, 9), ("b", "reach", 23, 23), ("c", "reach", 25, 1),
            ("d", "chat_shot", 26, 9)]
    kept, bare = _runner(), _runner()
    bare.chat_log = None
    for r in (kept, bare):
        for i, kind, day, hour in rows:
            r._keep({"id": i, "kind": kind, "text": i}, at=at(day, hour))
        assert r.transcript_days(skip="chat_shot") == {"2026-12-23": "a", "2026-12-25": "c"}
