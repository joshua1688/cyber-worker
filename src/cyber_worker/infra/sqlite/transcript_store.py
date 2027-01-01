"""聊天记录，存在 state.db 的 transcript 表：一直留着，清空才删。按 (at, id) 翻页（keyset pagination）。"""

from __future__ import annotations

import sqlite3

from cyber_worker.engine.ports.transcript import Entry
from cyber_worker.infra.sqlite.db import lock_of

_STATE = "state"


class SqliteTranscriptStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._lock = lock_of(conn)

    def put(self, entries: list[Entry], state: str | None = None) -> None:
        with self._lock, self.conn:
            self.conn.executemany(
                "INSERT INTO transcript (id, at, data) VALUES (?,?,?) "
                "ON CONFLICT (id) DO UPDATE SET at = excluded.at, data = excluded.data",
                [(e.id, e.at, e.data) for e in entries])
            if state is not None:
                self.conn.execute("INSERT INTO transcript_state (key, data) VALUES (?,?) "
                                  "ON CONFLICT (key) DO UPDATE SET data = excluded.data", (_STATE, state))

    def page(self, before: str = "", limit: int = 30) -> list[Entry]:
        with self._lock:
            if before:
                rows = self.conn.execute(
                    "SELECT t.id, t.at, t.data FROM transcript t, transcript b WHERE b.id = ? AND b.cleared = 0 "
                    "AND t.cleared = 0 AND (t.at, t.id) < (b.at, b.id) ORDER BY t.at DESC, t.id DESC LIMIT ?",
                    (before, limit)).fetchall()
            else:
                rows = self.conn.execute("SELECT id, at, data FROM transcript WHERE cleared = 0 "
                                         "ORDER BY at DESC, id DESC LIMIT ?", (limit,)).fetchall()
        return [Entry(r["id"], r["at"], r["data"]) for r in reversed(rows)]

    def containing(self, text: str) -> list[Entry]:
        with self._lock:
            rows = self.conn.execute("SELECT id, at, data FROM transcript WHERE cleared = 0 AND instr(data, ?) > 0 "
                                     "ORDER BY at, id", (text,)).fetchall()
        return [Entry(r["id"], r["at"], r["data"]) for r in rows]

    def firsts(self, skip: str = "") -> list[tuple[str, float]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, at FROM (SELECT id, at, ROW_NUMBER() OVER "
                "(PARTITION BY date(at, 'unixepoch', 'localtime') ORDER BY at, id) AS n FROM transcript "
                "WHERE cleared = 0 AND json_extract(data, '$.kind') IS NOT ?) WHERE n = 1 ORDER BY at, id", (skip,)).fetchall()
        return [(r["id"], r["at"]) for r in rows]

    def state(self) -> str:
        with self._lock:
            r = self.conn.execute("SELECT data FROM transcript_state WHERE key = ?", (_STATE,)).fetchone()
        return r["data"] if r else ""

    def clear(self) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM transcript WHERE cleared = 1")
            self.conn.execute("UPDATE transcript SET cleared = 1")

    def undo_clear(self) -> None:
        with self._lock, self.conn:
            self.conn.execute("UPDATE transcript SET cleared = 0")

    def purge(self) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM transcript WHERE cleared = 1")
