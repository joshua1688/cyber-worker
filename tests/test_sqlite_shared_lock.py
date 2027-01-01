"""几个存储共用一个连接：同时写也不报错、一条不少。"""
import threading

from cyber_worker.infra.sqlite.checkpoint_store import SqliteCheckpointStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.transcript_store import SqliteTranscriptStore


def test_stores_on_one_connection_can_write_at_the_same_time():
    conn = connect(":memory:")
    steps, talk, wrong = SqliteCheckpointStore(conn), SqliteTranscriptStore(conn), []

    def go(write):
        try:
            for i in range(400):
                write(i)
        except Exception as e:  # noqa: BLE001 线程里的错带出来
            wrong.append(repr(e))

    jobs = [threading.Thread(target=go, args=(w,)) for w in (
        lambda i: steps.put(f"a{i}", i, "{}"), lambda i: steps.put(f"b{i}", i, "{}"),
        lambda i: talk.put([], f"{i}"), lambda i: talk.put([], f"{i}"))]
    for j in jobs:
        j.start()
    for j in jobs:
        j.join()
    assert not wrong and len(steps.all()) == 800
