"""state.db 连接与建表：审计、监控的读取记录、待审队列、记忆和经验。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL,
    at            TEXT NOT NULL,
    flow          TEXT NOT NULL,
    step_id       TEXT NOT NULL,
    action        TEXT NOT NULL,
    status        TEXT NOT NULL,
    screenshot    TEXT,
    expected_page TEXT,
    page_score    REAL,
    dry_run       INTEGER NOT NULL,
    suspicious    INTEGER NOT NULL,
    detail        TEXT NOT NULL DEFAULT '',
    reviewed      INTEGER NOT NULL DEFAULT 0,
    platform      TEXT
);
CREATE INDEX IF NOT EXISTS audit_log_run ON audit_log (run_id);
CREATE TABLE IF NOT EXISTS monitor_runs (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    key      TEXT NOT NULL,          -- 应用/监控编号
    at       TEXT NOT NULL,
    ok       INTEGER NOT NULL,
    reason   TEXT NOT NULL DEFAULT '',
    run_id   TEXT,                   -- 审计里那次运行
    first    INTEGER NOT NULL DEFAULT 0,
    new      TEXT NOT NULL DEFAULT '[]',  -- 新的几段（JSON）
    matched  TEXT NOT NULL DEFAULT '',
    gap      INTEGER NOT NULL DEFAULT 0,
    tail     TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS monitor_runs_key ON monitor_runs (key, id);
CREATE TABLE IF NOT EXISTS review_queue (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,
    source      TEXT NOT NULL,
    app         TEXT NOT NULL,
    "to"        TEXT NOT NULL,
    draft       TEXT NOT NULL,
    said        TEXT NOT NULL DEFAULT '',
    why         TEXT NOT NULL DEFAULT '',
    flow        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending',
    final       TEXT NOT NULL DEFAULT '',
    reason      TEXT NOT NULL DEFAULT '',
    result      TEXT NOT NULL DEFAULT '',
    decided_at  TEXT NOT NULL DEFAULT '',
    run_id      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS review_queue_status ON review_queue (status, id);
CREATE TABLE IF NOT EXISTS records (
    kind        TEXT NOT NULL,           -- memory / lesson
    key         TEXT NOT NULL DEFAULT '',-- lesson：程序名
    data        TEXT NOT NULL,           -- JSON 列表
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (kind, key)
);
CREATE TABLE IF NOT EXISTS records_history (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    kind  TEXT NOT NULL,
    key   TEXT NOT NULL,
    data  TEXT NOT NULL,
    at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS monitor_state (
    key   TEXT PRIMARY KEY,
    tail  TEXT                       -- 读到哪了（最后几段，JSON）；NULL = 下次只记下现在的
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # 执行器在后台线程写，studio 在请求线程读：关掉线程检查，由调用方加锁
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """旧库补上后来加的列（CREATE TABLE IF NOT EXISTS 不会改已有的表）。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(audit_log)")}
    if "script" in cols and "flow" not in cols:  # 「宏 / 脚本」改叫「流程」以前的库：列名跟着改
        with conn:
            conn.execute("ALTER TABLE audit_log RENAME COLUMN script TO flow")
    if "app" in cols and "platform" not in cols:  # 这一列起初叫 app，和 Window.app（程序名）撞名
        with conn:
            conn.execute("ALTER TABLE audit_log RENAME COLUMN app TO platform")
    elif "platform" not in cols:  # 以前只记流程名，不知道是哪个平台的：旧记录留空，显示时按流程名去找
        with conn:
            conn.execute("ALTER TABLE audit_log ADD COLUMN platform TEXT")
