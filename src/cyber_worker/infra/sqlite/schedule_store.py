"""定时任务，存在 state.db。"""

from __future__ import annotations

import sqlite3
from dataclasses import fields

from cyber_worker.engine.ports.schedule import Job
from cyber_worker.infra.sqlite.db import lock_of

_COLUMNS = [f.name for f in fields(Job) if f.name != "id"]


def _job(row: sqlite3.Row) -> Job:
    d = dict(row)
    d["on"] = bool(d["on"])
    return Job(**d)


class SqliteScheduleStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._lock = lock_of(conn)

    def all(self) -> list[Job]:
        return [_job(r) for r in self.conn.execute("SELECT * FROM schedules ORDER BY id")]

    def get(self, job_id: int) -> Job | None:
        r = self.conn.execute("SELECT * FROM schedules WHERE id = ?", (job_id,)).fetchone()
        return _job(r) if r else None

    def add(self, job: Job) -> int:
        with self._lock, self.conn:
            cols = ", ".join(f'"{c}"' for c in _COLUMNS)  # on 是 SQL 的关键字，列名都加引号
            cur = self.conn.execute(f"INSERT INTO schedules ({cols}) VALUES ({', '.join('?' * len(_COLUMNS))})",
                                    [int(job.on) if c == "on" else getattr(job, c) for c in _COLUMNS])
        return int(cur.lastrowid)

    def update(self, job_id: int, **values) -> None:
        bad = [k for k in values if k not in _COLUMNS]
        if bad:
            raise ValueError(f"不能改这些：{bad}")
        if "on" in values:
            values["on"] = int(bool(values["on"]))
        with self._lock, self.conn:
            sets = ", ".join(f'"{k}" = ?' for k in values)
            self.conn.execute(f"UPDATE schedules SET {sets} WHERE id = ?", (*values.values(), job_id))

    def delete(self, job_id: int) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM schedules WHERE id = ?", (job_id,))
