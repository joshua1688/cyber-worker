"""正在做的事做到哪了，存在 state.db 的 checkpoints 表：一件事一行，做完就删。"""

from __future__ import annotations

import sqlite3

from cyber_worker.infra.sqlite.db import lock_of


class SqliteCheckpointStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._lock = lock_of(conn)

    def put(self, run_id: str, at: float, data: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("INSERT INTO checkpoints (run_id, at, data) VALUES (?,?,?) "
                              "ON CONFLICT (run_id) DO UPDATE SET at = excluded.at, data = excluded.data", (run_id, at, data))

    def all(self) -> list[tuple[str, float, str]]:
        with self._lock:
            rows = self.conn.execute("SELECT run_id, at, data FROM checkpoints ORDER BY at, run_id").fetchall()
        return [(r["run_id"], r["at"], r["data"]) for r in rows]

    def drop(self, run_id: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM checkpoints WHERE run_id = ?", (run_id,))
