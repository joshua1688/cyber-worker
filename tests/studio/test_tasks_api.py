"""审计页的任务和反馈：一天的任务、没办成、同样的错几次、停在哪一步、录像对得上、清空、反馈命令。"""
from __future__ import annotations

import io
import json
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
import yaml
from studio_fakes import client  # noqa: F401

from cyber_worker.engine.issue_report import FIELDS, PICTURE, heading
from cyber_worker.studio import feedback, updates
from cyber_worker.studio.commands.task import recent
from cyber_worker.studio.task_log import TaskLog
from cyber_worker.studio.wiring.planner import after_run

DAY = date.today().isoformat()
ASKS = [{"steps": ["打开微信"], "think": 2, "act": 1},
        {"steps": ["点输入框"], "think": 3, "act": 1, "failed": True}, {"tool": "fail"}]


def run(at, text, status="done", answer="好了", **k):
    return {"id": at, "at": f"{DAY}T{at}:20", "text": text, "status": status, "answer": answer, "sec": 20, "asks": [], **k}


def write(data, *rows):
    (data / "runs").mkdir(parents=True, exist_ok=True)
    (data / "runs" / f"{DAY}.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")


@pytest.fixture
def log(tmp_path):
    write(tmp_path, run("08:00", "发给「甲」", "failed", "没找到「甲」的输入框。", asks=ASKS), run("08:10", "查天气"),
          run("08:20", "聊天"), {"outcome_of": "08:20", "outcome": "not_possible"},
          run("08:30", "发给「乙」", "failed", "没找到「乙」的输入框。", asks=ASKS), run("08:40", "整理", "stopped", "已停下"))
    return TaskLog(tmp_path)


def test_day_lists_newest_first_with_unmet_and_repeats(log):
    rows = log.day(DAY)
    assert [r["status"] for r in rows] == ["stopped", "failed", "unmet", "done", "failed"]
    assert [r["times"] for r in rows if r["status"] == "failed"] == [2, 2]
    assert log.days() == [{"day": DAY, "runs": 5, "bad": 3}]


def test_detail_stops_at_the_step_before_it_gave_up(log):
    d = log.detail(f"{DAY}-0")
    assert [s["did"] for s in d["steps"]][:2] == ["打开微信", "点输入框"] and d["stop"] == 1 and d["video"] == ""
    for bad in (f"{DAY}-99", f"{DAY}-3", "../../x-1", "nope"):
        with pytest.raises(KeyError):
            log.detail(bad)


def test_steps_and_title_survive_the_recording_and_the_last_frame_is_kept(tmp_path):
    asks = [{**a, "at": at} for a, at in zip(ASKS, (4.0, 9.0, 12.0), strict=True)]
    write(tmp_path, run("08:30", "在微信里给「乙」发一句话", "failed", "没找到输入框。", asks=asks, title="给乙发消息",
                        recorded=3.0, shot="x.jpg"), {"recording_of": "08:30", "video": f"{DAY}/b.mp4"},
          run("08:40", "越界", "failed", "没成", id="z", video="../../secret.mp4", shot="../../x.jpg"))
    (tmp_path / "runs" / "frames").mkdir()
    (tmp_path / "runs" / "frames" / "x.jpg").write_bytes(b"jpg")
    (tmp_path / "secret.mp4").write_bytes(b"x")
    video = tmp_path / "recordings" / DAY / "b.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"x")
    log = TaskLog(tmp_path)
    d = log.detail(f"{DAY}-0")
    assert d["title"] == "给乙发消息" and d["video"] == f"{DAY}/b.mp4" and [s["t"] for s in d["steps"]] == [1.0, 6.0, 9.0]
    video.unlink()  # 录像到量清掉了：步骤、原因还在，停下的那一步用留下的画面
    d = log.detail(f"{DAY}-0")
    assert d["video"] == "" and d["reason"] and [s["pic"] for s in d["steps"]] == [False, True, False]
    st = SimpleNamespace(user_data=tmp_path)
    assert feedback.frame(st, f"{DAY}-0", 1) == b"jpg" and feedback.frame(st, f"{DAY}-0", 0) is None
    assert log.detail(f"{DAY}-2")["video"] == ""


@pytest.mark.parametrize(("text", "title"), [
    ("查天气", "查天气"),
    ("打开 https://www.example.com/a?b=1 这个相册，挑 3 张", "打开 example.com 这个相册"),
    ("加一个定时，每天早上 9 点签到，只领不花钱", "加一个定时，每天早上 9 点签到"),
    ("打开豆包（装了就用 App，没装用网页），直接跟她聊 10 个来回。", "打开豆包，直接跟她聊 10 个来回"),
    ("一" * 40, "一" * 23 + "…"),
])
def test_heading_is_the_first_clause_of_what_was_said(text, title):
    assert heading(text) == title


def test_run_log_saves_the_frame_apart_and_prunes_both(tmp_path):
    app = SimpleNamespace(config=SimpleNamespace(paths=SimpleNamespace(user_data=tmp_path), audit=SimpleNamespace(keep_days=1)))
    runs = tmp_path / "runs"
    (runs / "frames").mkdir(parents=True)
    for day in ("2020-01-01", "2020-01-02"):
        (runs / f"{day}.jsonl").write_text("{}")
        (runs / "frames" / f"{day}-a.jpg").write_bytes(b"x")
    after_run(app, {"used": lambda run: None})({"id": "k", "text": "做事", "status": "failed", "frame": b"jpg", "asks": []})
    assert sorted(f.name for f in runs.glob("*.jsonl")) == ["2020-01-02.jsonl", f"{DAY}.jsonl"]
    assert sorted(f.name for f in (runs / "frames").iterdir()) == ["2020-01-02-a.jpg", f"{DAY}-k.jpg"]
    TaskLog(tmp_path).delete_day(date.today())
    assert [f.name for f in (runs / "frames").iterdir()] == ["2020-01-02-a.jpg"]


def test_api_report_and_clear(client, tmp_path, monkeypatch):  # noqa: F811
    data = tmp_path / "user_data"
    write(data, run("08:00", "给老王说我不回家", "failed", "没找到输入框", asks=ASKS))
    assert client.get("/api/tasks", params={"day": DAY}).json()["tasks"][0]["status"] == "failed"
    got = client.get("/api/tasks/report", params={"id": f"{DAY}-0"}).json()
    plain = [p["text"] for f in got["fields"] for p in f["pieces"] if "mask" not in p]
    assert not got["checked"] and not any("回家" in t for t in plain)
    assert client.get(f"/api/tasks/{DAY}-9").status_code == 404
    assert client.get(f"/api/tasks/{DAY}-0/shot", params={"step": 0}).status_code == 404
    opened = []
    monkeypatch.setattr(updates, "open_page", opened.append)
    r = client.post("/api/commands/run", json={"id": "task.report_send", "args": {"title": "t", "fields": {"goal": "g"}}})
    assert r.status_code == 200 and opened[0].startswith(f"https://github.com/{updates.REPO}/issues/new?template=problem.md&title=t&body=")
    r = client.post("/api/commands/run", json={"id": "task.report_send",
                                               "args": {"title": "t", "fields": {"goal": "g"}, "picture": True}})
    assert "自己粘贴" in r.json()["say"] and not r.json().get("data")  # 这个平台贴不了：请用户自己贴
    assert opened[1].endswith("%E6%88%AA%E5%9B%BE%0A")  # 正文最后留出「截图」，没有占位的那一行
    client.post("/api/commands/run", json={"id": "audit.clear", "args": {"day": DAY}})
    assert client.get("/api/tasks", params={"day": DAY}).json()["tasks"] == []


def test_failed_tasks_for_the_assistant_are_only_the_ones_that_did_not_work(log, tmp_path):
    audit = SimpleNamespace(day_summary=lambda limit: [], entries=lambda **k: [], task_runs=list)
    app = SimpleNamespace(audit=audit, config=SimpleNamespace(audit=SimpleNamespace(keep_days=30)))
    ctx = SimpleNamespace(st=SimpleNamespace(user_data=tmp_path, app=app))
    assert [r["status"] for r in recent(ctx)] == ["failed", "unmet", "failed"]


@pytest.mark.parametrize(("url", "ok"), [("http://192.168.1.2:8080", True), ("http://localhost:11434/v1", True),
                                         ("http://127.0.0.1:1", True),
                                         ("https://api.example.com/v1", False), ("http://8.8.8.8", False), ("", False)])
def test_unmasked_words_only_go_to_a_model_on_this_network(url, ok):
    assert feedback.on_this_network(url) is ok


def test_the_repo_template_has_the_same_headings_and_adds_the_label():
    folder = Path(__file__).resolve().parents[2] / ".github" / "ISSUE_TEMPLATE"
    _, head, body = (folder / feedback.TEMPLATE).read_text(encoding="utf-8").split("---\n", 2)
    assert yaml.safe_load(head)["labels"] == "反馈"
    assert re.findall(r"(?m)^### (.+)$", body) == [name for _, name in FIELDS] + [PICTURE.removeprefix("### ")]


def _serve(text, status=200):
    class R(io.BytesIO):
        pass
    r = R(text.encode())
    r.status = status
    return lambda url, timeout: r


def test_group_comes_from_the_repo_or_the_built_in_one():
    good = json.dumps({"app": "QQ", "number": "123456789", "url": "https://example.com/g"})
    assert feedback.group(_serve(good))["svg"].startswith("<svg")
    for bad in ("[]", json.dumps({"app": "QQ", "url": "javascript:1"}), json.dumps({"app": "别的", "url": "https://a.b"})):
        assert feedback.group(_serve(bad)) is None

    def down(url, timeout):
        raise OSError
    for missing in (down, _serve("")):
        assert feedback.group(missing)["number"] == feedback.GROUP_DEFAULT["number"]


def test_different_crashes_are_not_counted_as_one(tmp_path):
    said = "程序出了点意外，这件事没做完"
    one = "AttributeError：x\nautomation/agent/loop.py:342 _work\nautomation/agent/whole_list.py:26 read_instead"
    same = "AttributeError: y\nautomation/agent/whole_list.py:31 read_instead"  # 改过几行，还是同一处
    write(tmp_path, *(run(f"0{i}:00", "查车票", "failed", said, crash=c) for i, c in
                      enumerate((one, same, "KeyError\nautomation/agent/loop.py:342 _work"))))
    assert [r["times"] for r in TaskLog(tmp_path).day(DAY)] == [1, 2, 2]


def test_the_report_says_where_it_broke_and_on_what(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "build_id", lambda: "abc123")
    asks = [{"tool": "device", "steps": ["打开「铁路12306」"]}, {"tool": "click", "did": []}, {"tool": "scroll", "did": []}]
    write(tmp_path, run("15:10", "在手机上打开铁路 12306，查车票", "failed", "程序出了点意外", asks=asks, title="查最快三趟",
                        crash="AttributeError: x\nautomation/agent/whole_list.py:26 read_instead",
                        device="手机（Pixel 6） 安卓 17", model="qwen"))
    app = SimpleNamespace(audit=SimpleNamespace(task_runs=list))
    f = feedback.failure_of(SimpleNamespace(user_data=tmp_path, app=app), f"{DAY}-0", "1.0.0")
    assert [s[0] for s in f.steps] == ["打开「铁路12306」", "正要滚动画面"]  # 「想了一下」不写
    assert "（abc123）" in f.version and "手机（Pixel 6） 安卓 17" in f.version and "模型 qwen" in f.version
    assert f.expected == "查最快三趟" and f.at == f"{DAY} 15:10"


def test_the_report_for_the_chat_is_blocks_to_read_plus_fields_to_fill(client, tmp_path):  # noqa: F811
    from cyber_worker.studio import issue_offer
    write(tmp_path / "user_data", run("08:00", "给老王说我不回家", "failed", "没找到输入框", asks=ASKS))
    st = client.app.state.studio
    got = issue_offer.prepare(st, f"{DAY}-0", "网页版才这样")
    assert "回家" not in str(got.card) and got.card["view"] == "blocks"  # 没有本机模型细查：原话整段抹掉
    assert [(f["type"], f["label"], f["value"]) for f in got.fields] == [("text", "补充", "网页版才这样")]  # 没有画面就不问带不带
    web = got.form({"补充": "只有网页版"})
    assert web.url.startswith(f"https://github.com/{updates.REPO}/issues/new?") and not web.file
    assert "回家" not in unquote(web.url) and "只有网页版" in unquote(web.url)
    reg = st.actions
    done = reg.run("task.report", {"note": "x"})
    assert done["offer"].key == f"issue:{DAY}-0" and done["card"]["heading"] == "反馈预览"
    steps = reg.query("failed_steps")
    assert "没找到输入框" in steps and "停在这里" in steps


def test_which_task_to_report_is_never_guessed(client, tmp_path):  # noqa: F811
    write(tmp_path / "user_data", run("08:00", "查天气", "failed", "网址打不开"), run("09:00", "订票", "failed", "没有票"))
    with pytest.raises(ValueError, match="查天气") as e:  # 退回时带上清单：不用再查一次
        client.app.state.studio.actions.run("task.report", {"note": "x"})
    assert "订票" in str(e.value)
