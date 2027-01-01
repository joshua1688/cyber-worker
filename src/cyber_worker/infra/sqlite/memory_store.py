"""记忆、经验：程序运行时写的数据，存在 state.db 的 records 表（按种类和键分开，内容是 JSON）。"""

from __future__ import annotations

import datetime
import json
import sqlite3

from cyber_worker.infra.sqlite.db import lock_of


class SqliteRecordStore:
    """kind：memory（记忆）/ lesson（某个程序的经验，key 是程序名）。每次保存留一条历史，记错了能查到是哪次。"""

    def __init__(self, conn: sqlite3.Connection, kind: str) -> None:
        self.conn, self.kind = conn, kind
        self._lock = lock_of(conn)

    def load(self, key: str = "") -> list[dict]:
        r = self.conn.execute("SELECT data FROM records WHERE kind = ? AND key = ?", (self.kind, key)).fetchone()
        return json.loads(r["data"]) if r else []

    def names(self) -> list[str]:
        return [r["key"] for r in self.conn.execute("SELECT key FROM records WHERE kind = ? ORDER BY key", (self.kind,))]

    def delete(self, key: str = "") -> None:
        """删掉这一份；修改历史里记一条空的，旧内容还在历史里。"""
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock, self.conn:
            if self.conn.execute("DELETE FROM records WHERE kind = ? AND key = ?", (self.kind, key)).rowcount:
                self.conn.execute("INSERT INTO records_history (kind, key, data, at) VALUES (?, ?, ?, ?)",
                                  (self.kind, key, "[]", now))

    def save(self, items: list[dict], key: str = "") -> None:
        data = json.dumps(items, ensure_ascii=False)
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock, self.conn:
            self.conn.execute("INSERT INTO records (kind, key, data, updated_at) VALUES (?, ?, ?, ?) "
                              "ON CONFLICT (kind, key) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
                              (self.kind, key, data, now))
            self.conn.execute("INSERT INTO records_history (kind, key, data, at) VALUES (?, ?, ?, ?)",
                              (self.kind, key, data, now))
            self.conn.execute("DELETE FROM records_history WHERE kind = ? AND key = ? AND id NOT IN "
                              "(SELECT id FROM records_history WHERE kind = ? AND key = ? ORDER BY id DESC LIMIT 50)",
                              (self.kind, key, self.kind, key))
