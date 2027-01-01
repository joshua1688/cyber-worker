from __future__ import annotations

import sqlite3
from datetime import date

from cyber_worker.automation.audit.logger import AuditEntry
from cyber_worker.automation.audit.reporter import USER_INTERRUPT
from cyber_worker.infra.sqlite.db import lock_of

# 这一步出了问题（工作流要修）。执行时你动了鼠标或键盘、程序让给你，也记成 aborted，但工作流没毛病，
# 和急停一样算「停下」不算失败（同 reporter.outcome）：不然应用页会把你自己打断的几十次都算成失败
_USER_STOP = f"(status = 'aborted' AND COALESCE(detail, '') LIKE '%{USER_INTERRUPT}%')"
_BAD = f"(status IN ('failed', 'aborted') AND NOT {_USER_STOP})"
_STOPPED = f"(status = 'cancelled' OR {_USER_STOP})"


class SqliteAuditStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._lock = lock_of(conn)

    def write(self, entry: AuditEntry) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO audit_log
                   (run_id, at, workflow, step_id, action, status, screenshot,
                    expected_page, page_score, dry_run, suspicious, detail, platform, label, task)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    entry.run_id,
                    entry.at.isoformat(timespec="seconds"),
                    entry.workflow,
                    entry.step_id,
                    entry.action,
                    entry.status.value,
                    entry.screenshot,
                    entry.expected_page,
                    entry.page_score,
                    int(entry.dry_run),
                    int(entry.suspicious),
                    entry.detail,
                    entry.platform,
                    entry.label,
                    entry.task,
                ),
            )

    def run(self, run_id: str) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM audit_log WHERE run_id = ? ORDER BY id", (run_id,)
            ).fetchall()

    def task_runs(self) -> list[dict]:
        """助手做事时跑的工作流，一次一行：哪次运行、哪件事、哪天开始、有没有出问题。"""
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT run_id, MAX(task) AS task, substr(MIN(at), 1, 10) AS day, MAX({_BAD}) AS bad
                    FROM audit_log WHERE task != '' GROUP BY run_id ORDER BY MIN(id)""").fetchall()
        return [{"run_id": r["run_id"], "task": r["task"], "day": r["day"], "bad": bool(r["bad"])} for r in rows]

    def unlinked_runs(self) -> list[dict]:
        """还没对过是哪件事跑的（加这一列以前的记录）。"""
        with self._lock:
            rows = self._conn.execute("""SELECT run_id, workflow, MIN(at) AS at FROM audit_log
                                         WHERE task IS NULL GROUP BY run_id ORDER BY MIN(id)""").fetchall()
        return [dict(r) for r in rows]

    def link(self, run_id: str, task: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE audit_log SET task = ? WHERE run_id = ?", (task, run_id))

    def entries(
        self,
        *,
        day: date | None = None,
        workflow: str | None = None,
        limit: int | None = 1000,
    ) -> list[dict]:
        sql, args = "SELECT * FROM audit_log WHERE 1=1", []
        if day is not None:
            sql += " AND substr(at, 1, 10) = ?"
            args.append(day.isoformat())
        if workflow:
            sql += " AND workflow = ?"
            args.append(workflow)
        sql += " ORDER BY id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    def runs(self) -> list[dict]:
        """每次运行一行，按先后：工作流名、开始时间、是不是空跑、有没有出问题（中止 / 出错）、
        是不是被停下（急停、你动了鼠标或键盘，不算出问题）；出了问题的，带上第一处出问题的步骤和原因（应用首页的卡片上显示）。"""
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT run_id, workflow, MAX(platform) AS platform, MIN(at) AS at, MAX(dry_run) AS dry,
                          MAX({_BAD}) AS bad, MAX({_STOPPED}) AS stopped
                   FROM audit_log GROUP BY run_id ORDER BY MIN(id)"""
            ).fetchall()
            first_bad = {r["run_id"]: r for r in self._conn.execute(
                f"""SELECT run_id, step_id, detail FROM audit_log WHERE id IN
                   (SELECT MIN(id) FROM audit_log WHERE {_BAD} GROUP BY run_id)"""
            ).fetchall()}
        out = []
        for r in rows:
            b = first_bad.get(r["run_id"])
            out.append({"run_id": r["run_id"], "workflow": r["workflow"], "platform": r["platform"], "at": r["at"],
                        "dry_run": bool(r["dry"]),
                        "bad": bool(r["bad"]), "stopped": bool(r["stopped"]) and not r["bad"],
                        "step_id": b["step_id"] if b else None,
                        "detail": b["detail"] if b else ""})
        return out

    def rename_workflow(self, old: str, new: str, platform: str | None = None) -> int:
        """工作流改了名：以前的记录跟着改名（记录按工作流名对应工作流，不改的话卡片上「最近一次」和审计历史都对不上）。
        给了 platform 就只改这个平台的（加上没记应用的旧记录），别的应用里同名的工作流不受影响。"""
        sql, args = "UPDATE audit_log SET workflow = ? WHERE workflow = ?", [new, old]
        if platform is not None:
            sql += " AND (platform = ? OR platform IS NULL)"
            args.append(platform)
        with self._lock, self._conn:
            cur = self._conn.execute(sql, args)
        return cur.rowcount

    def days(self, limit: int = 30) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT substr(at, 1, 10) AS d FROM audit_log ORDER BY d DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [r["d"] for r in rows]

    def day_summary(self, limit: int = 30) -> list[dict]:
        """最近有记录的几天，新的在前：每天跑了几次、几次出了问题（中止 / 出错；你自己停下的不算）。审计页的日期下拉用。"""
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT d, COUNT(*) AS runs, SUM(bad) AS bad FROM
                     (SELECT substr(MIN(at), 1, 10) AS d, MAX({_BAD}) AS bad
                      FROM audit_log GROUP BY run_id)
                   GROUP BY d ORDER BY d DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [{"day": r["d"], "runs": r["runs"], "bad": r["bad"] or 0} for r in rows]

    def delete_day(self, day: date) -> int:
        """删掉这一天的全部记录，返回删了几条。截图由调用方删（ScreenshotStorage.remove_day）。"""
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM audit_log WHERE substr(at, 1, 10) = ?", (day.isoformat(),))
        return cur.rowcount

    def delete_before(self, day: date) -> int:
        """删掉早于这一天的记录（保留期过了），返回删了几条。"""
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM audit_log WHERE substr(at, 1, 10) < ?", (day.isoformat(),))
        return cur.rowcount
