"""断点续做：重启打断的事从断的那步接着做；动过屏幕、发过东西的不自动接；做完不留存档。"""

import json
import threading
import time

import pytest
from live_fakes import D, FakeDriver, agent_runner, wait_end

from cyber_worker.automation.agent import checkpoint
from cyber_worker.automation.agent.chat_log import ChatLog
from cyber_worker.engine.planner.tools import traits
from cyber_worker.infra.sqlite.checkpoint_store import SqliteCheckpointStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.transcript_store import SqliteTranscriptStore


@pytest.fixture
def conn():
    return connect(":memory:")


def _boot(conn, answers, driver=None):
    """开一个工作室：读回聊天记录、认领断了的事。返回 (助手, 每次问模型时看到的)。"""
    r, _, _, asked = agent_runner(answers, driver)
    r.chat_log, r.checkpoints = ChatLog(SqliteTranscriptStore(conn)), SqliteCheckpointStore(conn)
    r.restore_chat()
    return r, asked


def _cut(conn, *answers, driver=None):
    """做完 answers 这几步、正在想下一步时断电。返回那件事的编号。"""
    stuck, reached = threading.Event(), threading.Event()
    r, _ = _boot(conn, [], driver)
    left = list(answers)

    def plan(*a, **k):
        if left:
            return left.pop(0)
        reached.set()
        stuck.wait(5)
        return D("finish", result="断电以后才答的，不算")
    r._plan = plan
    run_id = r.start("算一下 1+1 再告诉我")
    assert reached.wait(3)
    r.stop_saving()
    stuck.set()
    return run_id


def _texts(r):
    return [e["text"] for e in r.transcript() if e["kind"] == "reach"]


def test_a_cut_task_goes_on_from_where_it_stopped(conn):
    run_id = _cut(conn, D("calc", expr="1+1"))
    r, asked = _boot(conn, [D("finish", result="是 2")])
    assert not _texts(r)  # 会接着做，不说「再跟我说一声」
    assert r.resume_tasks() == [run_id]
    st = wait_end(r)
    assert st["id"] == run_id and st["note"] == "是 2" and st["text"] == "算一下 1+1 再告诉我"
    done = "\n".join(asked[0]["done"])
    assert "= 2" in done and checkpoint.RESUMED in done and len(asked) == 1  # 算过的不再算
    assert not SqliteCheckpointStore(conn).all()


def test_nothing_is_left_after_a_finished_task(conn):
    r, _ = _boot(conn, [D("calc", expr="1+1"), D("finish", result="2")])
    r.start("算一下")
    wait_end(r)
    end = time.monotonic() + 5  # 先报结束、随后才清存档：电脑忙时差一会儿
    while SqliteCheckpointStore(conn).all() and time.monotonic() < end:
        time.sleep(0.01)
    assert not SqliteCheckpointStore(conn).all() and _boot(conn, [])[0].resume_tasks() == []


def test_a_task_that_touched_the_screen_is_only_reported(conn):
    _cut(conn, D("calc", expr="1+1"), D("open", target="计算器"), D("click", target="e1"), driver=FakeDriver())
    r, _ = _boot(conn, [])
    assert r.resume_tasks() == [] and "做到一半" in _texts(r)[-1]


def _aged(conn, **changes):
    store = SqliteCheckpointStore(conn)
    run_id, at, text = store.all()[0]
    data = {**json.loads(text), **{k: v for k, v in changes.items() if k != "age"}}
    store.put(run_id, at - changes.get("age", 0), json.dumps(data))


@pytest.mark.parametrize("changes", [{"age": checkpoint.MAX_AGE + 60}, {"restarts": checkpoint.MAX_RESTARTS}, {"v": 0}])
def test_too_old_or_restarted_too_often_is_only_reported(conn, changes):
    _cut(conn, D("calc", expr="1+1"))
    _aged(conn, **changes)
    r, _ = _boot(conn, [])
    assert r.resume_tasks() == [] and "做到一半" in _texts(r)[-1]
    assert not SqliteCheckpointStore(conn).all()


def test_the_model_is_told_which_background_job_was_lost(conn):
    _cut(conn, D("calc", expr="1+1"))
    _aged(conn, jobs=["下载视频「甲」"], pending=["wait_agent", {}])
    r, asked = _boot(conn, [D("finish", result="好")])
    r.resume_tasks()
    wait_end(r)
    done = "\n".join(asked[0]["done"])
    assert "下载视频「甲」" in done and "wait_agent" not in done


def test_the_result_goes_back_to_the_chat_it_came_from(conn):
    run_id = _cut(conn, D("calc", expr="1+1"))
    _aged(conn, origin=["bot1", "chat9"])
    r, _ = _boot(conn, [D("finish", result="好")])
    back = []
    r.restore_origin = lambda *a: back.append(a)
    r.resume_tasks()
    wait_end(r)
    assert back == [(run_id, "bot1", "chat9")]


def test_everything_the_model_read_survives_the_round_trip():
    from types import SimpleNamespace as NS

    from cyber_worker.automation.agent.context import TaskState
    from cyber_worker.automation.agent.state import Run, Step
    from cyber_worker.engine.evidence import Fact
    run = Run("r1", "查一下")
    run.sources.add("标题", "https://a.b/c", "正文")
    run.facts = [Fact("甲", "三百元", 1, "2026", "杭州")]
    run.results.keep("很长的一段")
    run.cards = [{"kind": "show"}, card := {"kind": "files", "items": []}]
    run.files = card
    run.steps = [Step("上网搜", "先搜", sec=2.0)]
    st = TaskState({}, threading.Event(), run.trace, steers=["只看今年的"], asked=["哪个城市？"])
    data = json.loads(json.dumps(checkpoint.pack(run, st, [NS(title="分析「乙」")]), ensure_ascii=False))
    new = Run("r1", "")
    checkpoint.unpack(new, data)
    assert new.text == "查一下" and new.sources == run.sources and new.facts == run.facts
    assert new.results.texts == ["很长的一段"] and new.cards == [{"kind": "show"}] and new.steps[0].name == "上网搜"
    fresh = TaskState({}, threading.Event(), new.trace)
    fresh.pick_up(new.resumed)
    assert fresh.steers == ["只看今年的"] and fresh.asked == ["哪个城市？"] and "分析「乙」" in new.trace[-1]


def test_nothing_that_sends_changes_or_touches_the_screen_is_resumable():
    safe = traits.having(resumable=True)
    assert not safe & {"to_review", "app_do", "mcp_call", "net_replay", "to_tablet", "write_clipboard", "chat_along",
                       "download_file", "video_edit"}
    assert not safe & traits.having(acts=True) and not safe & (traits.having(screen=True) - {"use_skill"})
    assert not traits.of("没有这个工具").resumable


def test_a_dying_studio_does_not_count_a_killed_job_as_a_failed_task(conn):
    run_id = _cut(conn, D("calc", expr="1+1"))
    time.sleep(0.05)  # 断电后那件事自己「做完」了：不写进聊天记录
    r, _ = _boot(conn, [])
    assert [e for e in r.transcript() if e["kind"] == "run"] == [] and list(r._points) == [run_id]


def test_work_without_a_saved_point_is_called_unfinished(conn):
    run_id = _cut(conn, D("calc", expr="1+1"))
    SqliteCheckpointStore(conn).drop(run_id)
    r, _ = _boot(conn, [])
    assert r.resume_tasks() == [] and "做到一半" in _texts(r)[-1]


def test_sources_with_a_publish_date_are_saved_and_read_back():
    from datetime import date

    from cyber_worker.engine import cite
    s = cite.Source(1, "题", "https://a.cn/1", "字", date(2026, 12, 20))
    kept = json.loads(json.dumps({**checkpoint.asdict(s), "published": s.published.isoformat()}))
    assert checkpoint._source(kept) == s and checkpoint._source({**kept, "published": None}).published is None
