from datetime import datetime

from cyber_worker.automation.audit.logger import AuditEntry, StepStatus
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect


def test_roundtrip(tmp_path):
    store = SqliteAuditStore(connect(tmp_path / "state.db"))
    at = datetime(2026, 10, 23)
    store.write(AuditEntry("r1", at, "comment", "s02", "type", StepStatus.ABORTED,
                           expected_page="compose", page_score=0.4))
    store.write(AuditEntry("r1", at, "comment", "s03", "click", StepStatus.OK))
    rows = store.run("r1")
    assert [r["step_id"] for r in rows] == ["s02", "s03"]
    assert rows[0]["suspicious"] == 1 and rows[1]["suspicious"] == 0


def test_delete_day_and_retention(tmp_path):
    """清空某一天；保留期以前的记录和截图一起删。"""
    from datetime import date

    from cyber_worker.automation.screenshot.storage import ScreenshotStorage
    from cyber_worker.bootstrap import App
    from cyber_worker.config import Config

    store = SqliteAuditStore(connect(tmp_path / "state.db"))
    for day in (1, 10, 20, 23):
        store.write(AuditEntry(f"r{day}", datetime(2026, 10, day, 9), "comment", "s01", "click", StepStatus.OK))
        (tmp_path / "shots" / f"2026-10-{day:02d}").mkdir(parents=True)
    assert store.delete_day(date(2026, 10, 20)) == 1
    assert store.days() == ["2026-10-23", "2026-10-10", "2026-10-01"]

    cfg = Config()
    cfg.audit.keep_days = 7
    app = App(cfg, None, None, ScreenshotStorage(tmp_path / "shots"), store, None, None, None, None)
    assert app.prune_audit(date(2026, 10, 24)) == 2  # 早于 10-17 的
    assert store.days() == ["2026-10-23"]
    assert sorted(p.name for p in (tmp_path / "shots").iterdir()) == ["2026-10-20", "2026-10-23"]


def test_a_busy_day_is_not_cut_off(tmp_path):
    """一天超过 1000 条：按天取不截断（不然概况里的成功率会算错）。"""
    from datetime import date

    store = SqliteAuditStore(connect(tmp_path / "state.db"))
    for i in range(1005):
        store.write(AuditEntry(f"r{i}", datetime(2026, 10, 23, 9), "comment", "s01", "click", StepStatus.OK))
    assert len(store.entries(day=date(2026, 10, 23), limit=None)) == 1005
    assert len(store.entries()) == 1000


def test_runs_summarise_each_run(tmp_path):
    """每次运行一行：成功的只有时间；出了问题的带上第一处出问题的步骤和原因（应用首页的卡片上显示）。"""
    store = SqliteAuditStore(connect(tmp_path / "state.db"))
    store.write(AuditEntry("r1", datetime(2026, 10, 25, 9), "群聊天", "s01", "click", StepStatus.OK))
    store.write(AuditEntry("r2", datetime(2026, 10, 25, 10), "查看资料", "s01", "click", StepStatus.OK))
    store.write(AuditEntry("r2", datetime(2026, 10, 25, 10), "查看资料", "s02", "hover", StepStatus.ABORTED,
                           detail="s02 没找到要点的目标（等了 5 秒）"))
    ok, bad = store.runs()
    assert ok["workflow"] == "群聊天" and not ok["bad"] and ok["step_id"] is None
    assert bad["workflow"] == "查看资料" and bad["bad"] and bad["step_id"] == "s02" and "没找到" in bad["detail"]


def test_old_database_is_upgraded(tmp_path):
    """旧库：列名还叫 script、没有 app 列，打开时改名、补上，旧记录的应用是空的；
    改名给了应用就只改这个应用的（加上没记应用的旧记录）。"""
    import sqlite3

    path = tmp_path / "state.db"
    old = sqlite3.connect(path)
    old.execute("""CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, at TEXT NOT NULL,
        script TEXT NOT NULL, step_id TEXT NOT NULL, action TEXT NOT NULL, status TEXT NOT NULL, screenshot TEXT,
        expected_page TEXT, page_score REAL, dry_run INTEGER NOT NULL, suspicious INTEGER NOT NULL,
        detail TEXT NOT NULL DEFAULT '', reviewed INTEGER NOT NULL DEFAULT 0)""")
    old.execute("""INSERT INTO audit_log (run_id, at, script, step_id, action, status, dry_run, suspicious)
                   VALUES ('r0', '2026-10-25T09:00:00', 'chat', 's01', 'click', 'ok', 0, 0)""")
    old.commit()
    old.close()

    store = SqliteAuditStore(connect(path))
    at = datetime(2026, 10, 25, 10)
    store.write(AuditEntry("r1", at, "chat", "s01", "click", StepStatus.OK, platform="qq"))
    store.write(AuditEntry("r2", at, "chat", "s01", "click", StepStatus.OK, platform="wx"))
    assert [(r["run_id"], r["platform"]) for r in store.runs()] == [("r0", None), ("r1", "qq"), ("r2", "wx")]
    assert [e["label"] for e in store.entries()] == ["", "", ""]  # 旧库没有这一列：补上，空着

    assert store.rename_workflow("chat", "群聊天", "qq") == 2
    assert [(r["run_id"], r["workflow"]) for r in store.runs()] == [("r0", "群聊天"), ("r1", "群聊天"), ("r2", "chat")]


def test_audit_column_first_named_app_becomes_platform(tmp_path):
    """记平台的那一列起初叫 app（和 Window.app 程序名撞名）：打开时改名成 platform，数据还在。"""
    import sqlite3

    path = tmp_path / "state.db"
    store = SqliteAuditStore(connect(path))
    store.write(AuditEntry("r1", datetime(2026, 10, 25, 10), "chat", "s01", "click", StepStatus.OK, platform="qq"))
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE audit_log RENAME COLUMN platform TO app")  # 装成改名以前的库
    conn.commit()
    conn.close()

    assert [(r["run_id"], r["platform"]) for r in SqliteAuditStore(connect(path)).runs()] == [("r1", "qq")]


def test_day_summary_counts_runs_and_failures(tmp_path):
    """日期下拉：每天跑了几次（按运行算，不是按步骤）、几次出了问题，新的一天在前。"""
    store = SqliteAuditStore(connect(tmp_path / "state.db"))
    for run, day, status in (("a", 24, StepStatus.OK), ("a", 24, StepStatus.OK), ("b", 24, StepStatus.ABORTED),
                             ("c", 25, StepStatus.FAILED)):
        store.write(AuditEntry(run, datetime(2026, 10, day, 9), "chat", "s01", "click", status))
    assert store.day_summary() == [{"day": "2026-10-25", "runs": 1, "bad": 1}, {"day": "2026-10-24", "runs": 2, "bad": 1}]


def test_user_stops_and_panic_are_not_failures(tmp_path):
    """你动了鼠标或键盘被打断（记成 aborted）、急停：都是人为停下，不算失败（应用页「N 次失败」、日历红点），
    卡片上显示「已停下」；真没找到目标的才算。"""
    store = SqliteAuditStore(connect(tmp_path / "state.db"))
    at = datetime(2026, 10, 29, 20)
    store.write(AuditEntry("you", at, "QQ", "s01", "scroll", StepStatus.ABORTED, detail="检测到你在用电脑，已中止当前步骤"))
    store.write(AuditEntry("panic", at, "QQ", "s01", "click", StepStatus.CANCELLED, detail="急停"))
    store.write(AuditEntry("miss", at, "QQ", "s03", "click", StepStatus.ABORTED,
                           detail="s03 没找到要点的目标（等了 5 秒，最像的地方得分 0.33）"))
    you, panic, miss = store.runs()
    assert not you["bad"] and you["stopped"] and you["step_id"] is None
    assert not panic["bad"] and panic["stopped"]
    assert miss["bad"] and not miss["stopped"] and miss["step_id"] == "s03"
    assert store.day_summary() == [{"day": "2026-10-29", "runs": 3, "bad": 1}]


def test_a_database_from_before_the_rename_keeps_its_records(tmp_path):
    """工作流以前叫「流程」：列名 flow、聊天记录里的 flow_id、人格里建过流程的一次性加分，打开时都换成新名字。"""
    import json
    import sqlite3

    path = tmp_path / "state.db"
    SqliteAuditStore(connect(path)).write(AuditEntry("r1", datetime(2026, 12, 25, 9), "签到", "s01", "click", StepStatus.OK))
    conn = sqlite3.connect(path)
    for table in ("audit_log", "review_queue"):
        conn.execute(f"ALTER TABLE {table} RENAME COLUMN workflow TO flow")
    said = {"text": '键名 "flow_id": "x" 是用户自己打的字', "flow_id": "qq/flows/签到.yaml"}
    conn.execute("INSERT INTO transcript (id, at, data) VALUES ('m', 0, ?)", (json.dumps(said, ensure_ascii=False),))
    conn.execute("INSERT INTO records (kind, key, data, updated_at) VALUES ('persona', '', ?, '')",
                 (json.dumps([{"tasks": {"flow": True, "tour": True}}, {"name": "没做过任务的"}]),))
    conn.commit()
    conn.close()
    for _ in range(2):  # 再打开一次也一样
        new = connect(path)
        assert [r["workflow"] for r in SqliteAuditStore(new).runs()] == ["签到"]
        assert new.execute("SELECT workflow FROM review_queue").fetchall() == []
        got = json.loads(new.execute("SELECT data FROM transcript").fetchone()[0])
        assert got == {"text": said["text"], "workflow_id": said["flow_id"]}
        people = json.loads(new.execute("SELECT data FROM records").fetchone()[0])
        assert people == [{"tasks": {"tour": True, "workflow": True}}, {"name": "没做过任务的"}]
