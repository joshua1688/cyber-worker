"""工作流跑一次就是一件任务：成没成、停在哪一步、同样的错几次、拿不准的步骤、画面、反馈。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from studio_fakes import client, new_workflow  # noqa: F401

from cyber_worker.automation.audit.logger import AuditEntry, StepStatus
from cyber_worker.engine.ports.transcript import Entry
from cyber_worker.infra.sqlite.transcript_store import SqliteTranscriptStore
from cyber_worker.studio import feedback
from cyber_worker.studio.activity import Activity

START = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
DAY = START.date().isoformat()
MISSED = "s02 没找到要点的目标（等了 {} 秒，最像的地方得分 0.5{}）"


def write(client, run, *steps, minutes=0):  # noqa: F811
    for i, (step, action, status, detail, *rest) in enumerate(steps):
        client.audit.write(AuditEntry(run, START + timedelta(minutes=minutes, seconds=3 * i), "签到", step, action,
                                      StepStatus(status), detail=detail, platform="demo", **(rest[0] if rest else {})))


def day(client):  # noqa: F811
    return client.get("/api/tasks", params={"day": DAY}).json()["tasks"]


def test_runs_read_like_tasks(client):  # noqa: F811
    for n in (1, 2):
        write(client, f"bad{n}", ("s01", "click", "ok", "", {"label": "点「我的」"}), ("d01", "wait", "ok", ""),
              ("s02", "click", "aborted", MISSED.format(n, n), {"label": "点「签到」"}), minutes=n)
    write(client, "mine", ("s01", "click", "ok", ""), ("s02", "type", "aborted", "检测到你在用电脑，已中止当前步骤"), minutes=5)
    write(client, "good", ("s01", "click", "ok", "按文字找到「张三」，位置没变（置信度 0.99，窗口里有 3 处）"), minutes=9)
    good, mine, bad, again = day(client)
    assert [r["status"] for r in (good, mine, bad, again)] == ["done", "stopped", "failed", "failed"]
    assert bad["cause"] == again["cause"] != "" and bad["times"] == 2 and bad["reason"].startswith("没找到")
    d = client.get(f"/api/tasks/{bad['id']}").json()
    assert [(s["did"], s["ok"], s["sec"]) for s in d["steps"]] == [("点「我的」", True, 0), ("点「签到」", False, 3)]
    assert d["stop"] == 1
    d = client.get(f"/api/tasks/{good['id']}").json()
    assert d["steps"][0]["did"] == "点「张三」" and d["steps"][0]["unsure"]  # 以前的记录没记做了什么
    assert client.get(f"/api/tasks/{DAY}-fnope").status_code == 404


def test_a_run_past_midnight_is_listed_on_the_day_it_started(client):  # noqa: F811
    for i, at in enumerate((START.replace(hour=23, minute=59) - timedelta(days=1), START.replace(hour=0))):
        client.audit.write(AuditEntry("late", at, "签到", f"s0{i + 1}", "click", StepStatus.OK, platform="demo"))
    assert day(client) == []


def test_only_pictures_inside_the_data_folder_are_shown(client, tmp_path):  # noqa: F811
    (tmp_path / "out.webp").write_bytes(b"x")
    inside = tmp_path / "user_data" / "screenshots" / "a.webp"
    inside.parent.mkdir(parents=True, exist_ok=True)
    inside.write_bytes(b"RIFF0000WEBP")
    write(client, "p", ("s01", "click", "ok", "", {"screenshot": str(inside)}),
          ("s02", "click", "ok", "", {"screenshot": str(tmp_path / "out.webp")}))
    tid = day(client)[0]["id"]
    assert client.get(f"/api/tasks/{tid}/shot", params={"step": 0}).headers["content-type"] == "image/webp"
    assert client.get(f"/api/tasks/{tid}/shot", params={"step": 1}).status_code == 404


def test_a_failed_run_can_be_reported(client):  # noqa: F811
    write(client, "bad", ("s01", "click", "ok", ""), ("s02", "click", "aborted", MISSED.format(5, 3)))
    f = feedback.failure_of(client.app.state.studio, day(client)[0]["id"], "1.0")
    assert "签到" in f.text and [ok for _, ok in f.steps] == [True, False]


def task(tmp_path, *rows):
    (tmp_path / "user_data" / "runs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "user_data" / "runs" / f"{DAY}.jsonl").write_text(
        "\n".join(json.dumps({"text": "做事", "status": "done", "answer": "好了", "sec": 60, "asks": [], **r}, ensure_ascii=False)
                  for r in rows), encoding="utf-8")


def days(client):  # noqa: F811
    return client.get("/api/tasks/days").json()


def test_a_workflow_run_inside_a_task_is_a_step_of_it(client, tmp_path):  # noqa: F811
    end = (START + timedelta(seconds=50)).isoformat(timespec="seconds")
    task(tmp_path, {"id": "t1", "at": end, "asks": [{"steps": ["看验证码"], "at": 20.0}, {"steps": ["读结果"], "at": 40.0}]})
    write(client, "in", ("s01", "click", "aborted", MISSED.format(1, 1), {"label": "点「签到」", "task": "t1"}))
    write(client, "mine", ("s01", "click", "ok", ""), minutes=3)
    write(client, "lost", ("s01", "click", "ok", "", {"task": "没留下记录的事"}), minutes=5)
    rows = day(client)
    assert [r["id"][-4:] for r in rows] == ["lost", "mine", rows[2]["id"][-4:]] and len(rows) == 3
    assert days(client) == [{"day": DAY, "runs": 3, "bad": 0}]  # 里面的工作流没成，这件事办成了：不算失败
    d = client.get(f"/api/tasks/{rows[2]['id']}").json()
    [inner] = d["inner"]
    assert inner["after"] == -1 and not inner["listed"] and [s["did"] for s in inner["steps"]] == ["点「签到」"]
    task(tmp_path, {"id": "t1", "at": end, "asks": [{"steps": ["打开网页"], "at": 0.0},
                                                      {"steps": ["用现有工作流「签到」"], "at": 30.0}]})
    [inner] = client.get(f"/api/tasks/{DAY}-0").json()["inner"]
    assert inner["after"] == 1 and inner["listed"]  # 模型挑的：排在写着它名字的那一步下面


def test_older_runs_are_linked_only_when_time_and_chat_agree(client, tmp_path):  # noqa: F811
    end = (START + timedelta(seconds=50)).isoformat(timespec="seconds")
    task(tmp_path, {"id": "t1", "at": end})
    write(client, "in", ("s01", "click", "ok", ""))
    write(client, "later", ("s01", "click", "ok", ""), minutes=30)
    st = client.app.state.studio
    with client.audit._conn as conn:
        conn.execute("UPDATE audit_log SET task = NULL")
    st.app.transcript = SqliteTranscriptStore(client.audit._conn)
    st.app.transcript.put([Entry("e1", 1.0, json.dumps({"kind": "run", "run": {
        "id": "t1", "steps": [{"name": "用现有工作流「签到」"}]}}, ensure_ascii=False))])
    assert Activity(st).link_old_runs() == 1 and Activity(st).link_old_runs() == 0
    assert [r["run_id"] for r in client.audit.task_runs()] == ["in"] and len(day(client)) == 2
