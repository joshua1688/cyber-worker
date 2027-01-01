"""监控的读取记录（每次读到了什么、哪些是新的）和「读到哪了」（最后几段），存在 state.db。"""

from __future__ import annotations

import json
import sqlite3

from cyber_worker.engine.ports.monitor import MonitorRun, Piece
from cyber_worker.infra.sqlite.db import lock_of


def _row(r: sqlite3.Row) -> MonitorRun:
    return MonitorRun(at=r["at"], ok=bool(r["ok"]), reason=r["reason"], run_id=r["run_id"], first=bool(r["first"]),
                      new=[Piece(**p) for p in json.loads(r["new"])], matched=r["matched"], gap=bool(r["gap"]),
                      tail=json.loads(r["tail"]))


class SqliteMonitorStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._lock = lock_of(conn)

    def add(self, key: str, run: MonitorRun) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO monitor_runs (key, at, ok, reason, run_id, first, new, matched, gap, tail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, run.at, int(run.ok), run.reason, run.run_id, int(run.first),
                 json.dumps([p.shown() for p in run.new], ensure_ascii=False), run.matched, int(run.gap),
                 json.dumps(run.tail, ensure_ascii=False)))
            if run.ok:
                self.conn.execute("INSERT INTO monitor_state (key, tail) VALUES (?, ?) "
                                  "ON CONFLICT(key) DO UPDATE SET tail = excluded.tail",
                                  (key, json.dumps(run.tail, ensure_ascii=False)))

    def last(self, key: str) -> MonitorRun | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM monitor_runs WHERE key = ? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        return _row(r) if r else None

    def runs(self, key: str, limit: int = 50) -> list[MonitorRun]:
        """最近几次读取，新的在前。"""
        with self._lock:
            rows = self.conn.execute("SELECT * FROM monitor_runs WHERE key = ? ORDER BY id DESC LIMIT ?",
                                     (key, limit)).fetchall()
        return [_row(r) for r in rows]

    def tail(self, key: str) -> list[str] | None:
        with self._lock:
            r = self.conn.execute("SELECT tail FROM monitor_state WHERE key = ?", (key,)).fetchone()
        return json.loads(r["tail"]) if r and r["tail"] is not None else None

    def forget(self, key: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("UPDATE monitor_state SET tail = NULL WHERE key = ?", (key,))

    def remove(self, key: str) -> None:
        """监控删掉了：它的记录一起删。"""
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM monitor_runs WHERE key = ?", (key,))
            self.conn.execute("DELETE FROM monitor_state WHERE key = ?", (key,))
