"""消息账（聊天软件里收发的消息），存在 state.db 的 chat_messages 表。每个会话只留最近的。"""

from __future__ import annotations

import sqlite3
import time

from cyber_worker.engine.ports.notify import Logged
from cyber_worker.infra.sqlite.db import lock_of

KEEP = 500             # 每个会话最多留几条
KEEP_DAYS = 30         # 最多留几天
TEXT_MAX = 1000        # 一条记多少字


class SqliteChatLog:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._lock = lock_of(conn)

    def add(self, item: Logged) -> None:
        at = item.at or time.time()
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO chat_messages (bot, chat, msg_id, by, text, reply_to, run_id, at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT (bot, chat, msg_id) DO UPDATE SET text = excluded.text, "
                "run_id = CASE WHEN excluded.run_id != '' THEN excluded.run_id ELSE chat_messages.run_id END",
                (item.bot, item.chat, item.msg_id, item.by, item.text[:TEXT_MAX], item.reply_to, item.run_id, at))
            self.conn.execute("DELETE FROM chat_messages WHERE at < ?", (at - KEEP_DAYS * 86400,))
            self.conn.execute(
                "DELETE FROM chat_messages WHERE bot = ? AND chat = ? AND at < (SELECT at FROM chat_messages "
                "WHERE bot = ? AND chat = ? ORDER BY at DESC LIMIT 1 OFFSET ?)",
                (item.bot, item.chat, item.bot, item.chat, KEEP - 1))

    def get(self, bot: str, chat: str, msg_id: str) -> Logged | None:
        r = self.conn.execute("SELECT * FROM chat_messages WHERE bot = ? AND chat = ? AND msg_id = ?",
                              (bot, chat, msg_id)).fetchone()
        return Logged(**dict(r)) if r else None
