"""待审队列，存在 state.db。"""

from __future__ import annotations

import datetime
import sqlite3
from dataclasses import fields

from cyber_worker.engine.ports.review import STATUSES, ReviewItem
from cyber_worker.infra.sqlite.db import lock_of

_COLUMNS = [f.name for f in fields(ReviewItem) if f.name != "id"]


class SqliteReviewQueue:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._lock = lock_of(conn)

    def add(self, item: ReviewItem) -> int:
        row = {c: getattr(item, c) for c in _COLUMNS}
        row["created_at"] = row["created_at"] or datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock, self.conn:
            cols = ", ".join(f'"{c}"' for c in _COLUMNS)  # to 是 SQL 的关键字，列名都加引号
            cur = self.conn.execute(f"INSERT INTO review_queue ({cols}) VALUES ({', '.join('?' * len(_COLUMNS))})",
                                    [row[c] for c in _COLUMNS])
        return int(cur.lastrowid)

    def get(self, item_id: int) -> ReviewItem | None:
        r = self.conn.execute("SELECT * FROM review_queue WHERE id = ?", (item_id,)).fetchone()
        return ReviewItem(**dict(r)) if r else None

    def items(self, statuses: tuple[str, ...] = (), limit: int = 200) -> list[ReviewItem]:
        where = f"WHERE status IN ({', '.join('?' * len(statuses))})" if statuses else ""
        rows = self.conn.execute(f"SELECT * FROM review_queue {where} ORDER BY id DESC LIMIT ?", (*statuses, limit))
        return [ReviewItem(**dict(r)) for r in rows]

    def update(self, item_id: int, **values) -> None:
        bad = [k for k in values if k not in _COLUMNS]
        if bad or ("status" in values and values["status"] not in STATUSES):
            raise ValueError(f"不能改这些：{bad or values['status']}")
        with self._lock, self.conn:
            sets = ", ".join(f'"{k}" = ?' for k in values)
            self.conn.execute(f"UPDATE review_queue SET {sets} WHERE id = ?", (*values.values(), item_id))
