"""抓包记录的存储：列表、头、认出的一条条进 SQLite（user_data/netcap/netcap.db，单独一个库，不挤 state.db），
正文按分类放文件：bodies/<网站类型>/<网站>/<日期>/<编号>.body（请求正文 .req）。"""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from cyber_worker.automation.netcap.model import Captured, Row, WsMessage, header
from cyber_worker.automation.netcap.query import Query

SCHEMA = """
CREATE TABLE IF NOT EXISTS exchanges (
    id          TEXT PRIMARY KEY,
    session     TEXT NOT NULL DEFAULT '',
    started     REAL NOT NULL,
    ended       REAL NOT NULL,
    ms          INTEGER NOT NULL DEFAULT 0,
    method      TEXT NOT NULL,
    url         TEXT NOT NULL,
    scheme      TEXT NOT NULL DEFAULT '',
    host        TEXT NOT NULL DEFAULT '',
    site        TEXT NOT NULL DEFAULT '',
    site_kind   TEXT NOT NULL DEFAULT '',
    page_site   TEXT NOT NULL DEFAULT '',
    status      INTEGER NOT NULL DEFAULT 0,
    reason      TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL DEFAULT '',
    mime        TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL DEFAULT '',
    req_headers TEXT NOT NULL DEFAULT '[]',
    resp_headers TEXT NOT NULL DEFAULT '[]',
    req_size    INTEGER NOT NULL DEFAULT 0,
    size        INTEGER NOT NULL DEFAULT 0,
    body_file   TEXT NOT NULL DEFAULT '',
    req_file    TEXT NOT NULL DEFAULT '',
    kept        INTEGER NOT NULL DEFAULT 0,
    truncated   INTEGER NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT '',
    items       INTEGER NOT NULL DEFAULT 0,
    client      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS exchanges_started ON exchanges (started);
CREATE INDEX IF NOT EXISTS exchanges_site ON exchanges (site, started);
CREATE INDEX IF NOT EXISTS exchanges_page ON exchanges (page_site, started);
CREATE TABLE IF NOT EXISTS items (
    rowid_      INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange    TEXT NOT NULL,
    n           INTEGER NOT NULL,
    started     REAL NOT NULL,
    site        TEXT NOT NULL DEFAULT '',
    page_site   TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL DEFAULT '',
    data        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS items_page ON items (page_site, started);
CREATE INDEX IF NOT EXISTS items_exchange ON items (exchange);
CREATE TABLE IF NOT EXISTS ws_messages (
    rowid_      INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange    TEXT NOT NULL,
    t           REAL NOT NULL,
    from_client INTEGER NOT NULL,
    opcode      INTEGER NOT NULL,
    size        INTEGER NOT NULL,
    data        BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS ws_exchange ON ws_messages (exchange, rowid_);
"""

COLUMNS = ("id, session, started, ended, method, url, host, site, site_kind, page_site, status, kind, mime, content, "
           "size, kept, truncated, error, items, client")
BODY_SCAN = 2 * 1024 * 1024  # 按正文搜时每个正文最多看这么多


def _searchable(data: bytes) -> str:
    """正文转成能搜的字：JSON 里的中文常写成 \\u5f20，按解开后的找。"""
    text = data.decode("utf-8", "replace")
    if "\\u" in text:
        with contextlib.suppress(ValueError):
            return json.dumps(json.loads(text), ensure_ascii=False)
    return text


def _referer(r: sqlite3.Row) -> str:
    """发起这个请求的网页（Referer）；查询没带请求头就是空的。"""
    if "req_headers" not in r.keys():  # noqa: SIM118 - sqlite3.Row 的 in 比的是值不是列名
        return ""
    try:
        return header(json.loads(r["req_headers"] or "[]"), "referer")
    except (ValueError, TypeError):
        return ""


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in ".-_" else "_" for c in name)[:80] or "_"


class SqliteExchangeStore:
    """线程安全：代理的记录线程写，页面和助手读。"""

    def __init__(self, folder: Path):
        self.folder = folder
        self.bodies = folder / "bodies"
        folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(folder / "netcap.db", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        if "client" not in {r[1] for r in self.conn.execute("PRAGMA table_info(exchanges)")}:  # 旧库补上「从哪来的」
            self.conn.execute("ALTER TABLE exchanges ADD COLUMN client TEXT NOT NULL DEFAULT ''")

    # ---------- 写 ----------
    def _file(self, c: Captured, suffix: str) -> Path:
        day = time.strftime("%Y%m%d", time.localtime(c.exchange.started))
        return self.bodies / _safe(c.site_kind) / _safe(c.site or c.host) / day / f"{c.exchange.id}{suffix}"

    def put(self, c: Captured) -> None:
        ex = c.exchange
        body_file = req_file = ""
        if c.body is not None:
            path = self._file(c, ".body")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(c.body)
            body_file = str(path.relative_to(self.folder))
        if ex.req_body:
            path = self._file(c, ".req")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(ex.req_body)
            req_file = str(path.relative_to(self.folder))
        ended = ex.ended or ex.started
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO exchanges (id, session, started, ended, ms, method, url, scheme, host, site, "
                "site_kind, page_site, status, reason, kind, mime, content, req_headers, resp_headers, req_size, size, "
                "body_file, req_file, kept, truncated, error, items, client) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ex.id, c.session, ex.started, ended, int((ended - ex.started) * 1000), ex.method, ex.url,
                 ex.url.split(":", 1)[0], c.host, c.site, c.site_kind, c.page_site, ex.status, ex.reason, c.kind,
                 c.mime, c.content, json.dumps(ex.req_headers, ensure_ascii=False),
                 json.dumps(ex.resp_headers, ensure_ascii=False), ex.req_size, ex.resp_size, body_file, req_file,
                 int(c.body is not None), int(ex.truncated), ex.error, len(c.items), ex.client))
            if c.items:
                self.conn.executemany(
                    "INSERT INTO items (exchange, n, started, site, page_site, kind, data) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(ex.id, i, ex.started, c.site, c.page_site, it.get("kind", ""),
                      json.dumps(it, ensure_ascii=False)) for i, it in enumerate(c.items)])
            self._count(ex.id)  # 流式的响应先记过、边收边加过条：再记一次时条数按实际的算

    def _count(self, exchange_id: str) -> None:
        self.conn.execute("UPDATE exchanges SET items = (SELECT COUNT(*) FROM items WHERE exchange = ?) WHERE id = ?",
                          (exchange_id, exchange_id))
        self.conn.execute("UPDATE exchanges SET content = COALESCE((SELECT kind FROM items WHERE exchange = ? "
                          "GROUP BY kind ORDER BY COUNT(*) DESC LIMIT 1), '') WHERE id = ? AND content = ''",
                          (exchange_id, exchange_id))

    def add_items(self, exchange_id: str, items: list[dict]) -> None:
        """一个还开着的连接（WebSocket、流式返回）边收边认出的条：接在它已有的后面。"""
        if not items:
            return
        with self._lock, self.conn:
            r = self.conn.execute("SELECT site, page_site, (SELECT COALESCE(MAX(n) + 1, 0) FROM items WHERE exchange = ?) "
                                  "FROM exchanges WHERE id = ?", (exchange_id, exchange_id)).fetchone()
            if r is None:
                return
            site, page_site, n0 = r
            now = time.time()
            self.conn.executemany(
                "INSERT INTO items (exchange, n, started, site, page_site, kind, data) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(exchange_id, n0 + i, now, site, page_site, it.get("kind", ""), json.dumps(it, ensure_ascii=False))
                 for i, it in enumerate(items)])
            self._count(exchange_id)

    def put_ws(self, exchange_id: str, m: WsMessage) -> None:
        with self._lock, self.conn:
            self.conn.execute("INSERT INTO ws_messages (exchange, t, from_client, opcode, size, data) "
                              "VALUES (?, ?, ?, ?, ?, ?)", (exchange_id, m.t, int(m.from_client), m.opcode, m.size, m.data))

    # ---------- 读 ----------
    @staticmethod
    def _row(r: sqlite3.Row) -> Row:
        return Row(id=r["id"], started=r["started"], ended=r["ended"], method=r["method"], url=r["url"], host=r["host"],
                   site=r["site"], site_kind=r["site_kind"], page_site=r["page_site"], status=r["status"], kind=r["kind"],
                   mime=r["mime"], content=r["content"], size=r["size"], kept=bool(r["kept"]),
                   truncated=bool(r["truncated"]), error=r["error"], items=r["items"], session=r["session"],
                   page_url=_referer(r), client=r["client"])

    def rows(self, q: Query) -> list[Row]:
        where: list[str] = ["1=1"]
        args: list = []
        if q.since:
            where.append("started >= ?")
            args.append(q.since)
        if q.until:
            where.append("started <= ?")
            args.append(q.until)
        if q.method:
            where.append("method = ?")
            args.append(q.method.upper())
        if q.kinds:
            where.append(f"kind IN ({','.join('?' * len(q.kinds))})")
            args += sorted(q.kinds)
        if q.contents:
            where.append(f"content IN ({','.join('?' * len(q.contents))})")
            args += sorted(q.contents)
        if q.site:
            where.append("(site = ? OR page_site = ? OR host = ?)")
            args += [q.site, q.site, q.site]
        if q.site_kind:
            where.append("site_kind = ?")
            args.append(q.site_kind)
        for col, lo, hi in (("status", q.status_from, q.status_to), ("ms", q.ms_from, q.ms_to)):
            if lo is not None:
                where.append(f"{col} >= ?")
                args.append(lo)
            if hi is not None:
                where.append(f"{col} <= ?")
                args.append(hi)
        if q.protocol == "ws":
            where.append("kind = 'ws'")
        elif q.protocol in ("http", "https"):
            where.append("scheme = ? AND kind != 'ws'")
            args.append(q.protocol)
        if q.errors:
            where.append("(error != '' OR status >= 400)")
        if q.client:
            where.append("client LIKE ?")
            args.append(q.client + "%")
        match = q.matcher()
        only_url = q.scopes == {"url"} and match is not None and not q.regex
        if only_url:  # 只搜网址：交给数据库
            where.append("url LIKE ?" if not q.case else "instr(url, ?) > 0")
            args.append(f"%{q.text}%" if not q.case else q.text)
        sql = f"SELECT {COLUMNS}, req_headers, resp_headers, body_file, req_file FROM exchanges " \
              f"WHERE {' AND '.join(where)} ORDER BY started DESC"
        out: list[Row] = []
        with self._lock:
            cur = self.conn.execute(sql if match is not None and not only_url else sql + " LIMIT ?",
                                    args if match is not None and not only_url else [*args, q.limit])
            for r in cur:
                if match is not None and not only_url and not self._hit(r, q, match):
                    continue
                out.append(self._row(r))
                if len(out) >= q.limit:
                    break
        return out

    def _hit(self, r: sqlite3.Row, q: Query, match) -> bool:
        if "url" in q.scopes and match(r["url"]):
            return True
        if "req_headers" in q.scopes and match(r["req_headers"]):
            return True
        if "resp_headers" in q.scopes and match(r["resp_headers"]):
            return True
        for scope, col in (("resp_body", "body_file"), ("req_body", "req_file")):
            if scope in q.scopes and r[col]:
                try:
                    with open(self.folder / r[col], "rb") as f:
                        if match(_searchable(f.read(BODY_SCAN))):
                            return True
                except OSError:
                    continue
        return False

    def detail(self, exchange_id: str) -> dict | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM exchanges WHERE id = ?", (exchange_id,)).fetchone()
            if r is None:
                return None
            ws = self.conn.execute("SELECT COUNT(*) FROM ws_messages WHERE exchange = ?", (exchange_id,)).fetchone()[0]
        d = dict(r)
        d["req_headers"] = [tuple(x) for x in json.loads(d["req_headers"])]
        d["resp_headers"] = [tuple(x) for x in json.loads(d["resp_headers"])]
        d["kept"], d["truncated"], d["ws_messages"] = bool(d["kept"]), bool(d["truncated"]), ws
        return d

    def _read(self, exchange_id: str, col: str) -> bytes | None:
        with self._lock:
            r = self.conn.execute(f"SELECT {col} FROM exchanges WHERE id = ?", (exchange_id,)).fetchone()
        if r is None or not r[0]:
            return None
        try:
            return (self.folder / r[0]).read_bytes()
        except OSError:
            return None

    def body(self, exchange_id: str) -> bytes | None:
        return self._read(exchange_id, "body_file")

    def request_body(self, exchange_id: str) -> bytes | None:
        return self._read(exchange_id, "req_file")

    def ws_messages(self, exchange_id: str, limit: int = 500) -> list[WsMessage]:
        with self._lock:
            cur = self.conn.execute("SELECT t, from_client, opcode, size, data FROM ws_messages WHERE exchange = ? "
                                    "ORDER BY rowid_ LIMIT ?", (exchange_id, limit))
            return [WsMessage(r[0], bool(r[1]), r[2], r[3], bytes(r[4])) for r in cur]

    def items(self, *, since: float = 0, site: str = "", content: str = "", exchange_id: str = "",
              limit: int = 500) -> list[dict]:
        where: list[str] = ["started >= ?"]
        args: list = [since]
        if site:
            where.append("(site = ? OR page_site = ?)")
            args += [site, site]
        if content:
            where.append("kind = ?")
            args.append(content)
        if exchange_id:
            where.append("exchange = ?")
            args.append(exchange_id)
        with self._lock:
            cur = self.conn.execute(f"SELECT exchange, data FROM items WHERE {' AND '.join(where)} "
                                    "ORDER BY started, exchange, n LIMIT ?", [*args, limit])
            return [{**json.loads(r[1]), "exchange": r[0]} for r in cur]

    def summary(self, since: float = 0) -> dict:
        """分类的数：网站类型 → 网站 → 条数，资源类型、内容类型各多少条。"""
        with self._lock:
            sites = self.conn.execute(
                "SELECT site_kind, CASE WHEN page_site != '' THEN page_site ELSE site END AS s, COUNT(*) "
                "FROM exchanges WHERE started >= ? GROUP BY site_kind, s ORDER BY COUNT(*) DESC", (since,)).fetchall()
            kinds = self.conn.execute("SELECT kind, COUNT(*) FROM exchanges WHERE started >= ? GROUP BY kind",
                                      (since,)).fetchall()
            contents = self.conn.execute("SELECT kind, COUNT(*) FROM items WHERE started >= ? GROUP BY kind",
                                         (since,)).fetchall()
        tree: dict[str, dict[str, int]] = {}
        for k, s, n in sites:
            tree.setdefault(k or "其他", {})[s] = n
        return {"sites": tree, "kinds": dict(kinds), "contents": dict(contents)}

    def sessions(self) -> list[dict]:
        with self._lock:
            cur = self.conn.execute("SELECT session, MIN(started), MAX(started), COUNT(*) FROM exchanges "
                                    "GROUP BY session ORDER BY MIN(started) DESC")
            return [{"session": r[0], "from": r[1], "to": r[2], "n": r[3]} for r in cur]

    # ---------- 清理 ----------
    def prune(self, before: float) -> int:
        with self._lock, self.conn:
            ids = [r[0] for r in self.conn.execute("SELECT id FROM exchanges WHERE started < ?", (before,))]
            self.conn.execute("DELETE FROM exchanges WHERE started < ?", (before,))
            self.conn.execute("DELETE FROM items WHERE started < ?", (before,))
            self.conn.execute("DELETE FROM ws_messages WHERE exchange NOT IN (SELECT id FROM exchanges)")
        day = time.strftime("%Y%m%d", time.localtime(before))
        if self.bodies.is_dir():  # 正文按日期分的文件夹：早于那天的整个删
            for folder in self.bodies.glob("*/*/*"):
                if folder.is_dir() and folder.name < day:
                    shutil.rmtree(folder, ignore_errors=True)
            for folder in sorted(self.bodies.glob("*/*"), reverse=True) + sorted(self.bodies.glob("*")):
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
        return len(ids)

    def clear(self) -> None:
        with self._lock, self.conn:
            for t in ("exchanges", "items", "ws_messages"):
                self.conn.execute(f"DELETE FROM {t}")
        shutil.rmtree(self.bodies, ignore_errors=True)

    def close(self) -> None:
        with self._lock:
            self.conn.close()
