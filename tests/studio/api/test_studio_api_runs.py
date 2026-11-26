"""Runs and hotkeys: dry runs, waiting for the user, panic, chimes."""

import threading

from fakes import FakeActivity, FakeHotkeys, FakeIO
from fastapi.testclient import TestClient
from helpers import pattern, screen_with
from studio_fakes import (
    WS,
    fake_clicks,
    fake_listen,
    new_flow,
    win_config,
)

from cyber_worker.bootstrap import App
from cyber_worker.flow.executor import Executor
from cyber_worker.flow.io.hotkeys import HotkeyManager
from cyber_worker.flow.runner import Runner
from cyber_worker.flow.screenshot.storage import ScreenshotStorage
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.studio.server import create_app


def test_dry_run_streams_progress_then_audit(client):
    d = new_flow(client)
    sid = d["id"]
    client.post(f"/api/flows/{sid}/capture")
    client.post(f"/api/flows/{sid}/anchors", json={"page": "compose", "x": 50, "y": 40, "w": 40, "h": 30})
    flow = client.get(f"/api/flows/{sid}/detail").json()["flow"]
    flow["variables"] = ["draft"]
    flow["steps"] = [
        {"id": "s01", "action": "click", "x": 20, "y": 30},
        {"id": "s02", "action": "type", "text": "{draft}", "expected_page": "compose"},
        {"id": "s03", "action": "key", "combo": "enter", "sends": True, "expected_page": "compose"},
    ]
    assert client.put(f"/api/flows/{sid}/detail", json=flow).json()["problems"] == []

    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{sid}/run", json={"dry_run": True, "variables": {"draft": "好看"}})
        events = []
        while not (events and events[-1].get("state") == "done"):
            events.append(ws.receive_json())
    entries = [e["entry"] for e in events if e["type"] == "run_entry"]
    assert [e["status"] for e in entries] == ["ok", "ok", "skipped"]
    assert entries[-1]["screenshot_url"]
    assert events[-1]["status"] == "dry_run_stopped"
    assert client.io.typed() == "好看" and ("combo", "enter") not in client.io.calls

    audit = client.get("/api/audit").json()
    assert audit["report"]["runs"] == 1 and audit["report"]["success_rate"] == 1.0
    first = audit["entries"][0]
    assert client.post(f"/api/audit/{first['id']}", json={"reviewed": 1}).status_code == 200
    assert client.get("/api/audit", params={"unreviewed": True}).json()["entries"][0]["id"] != first["id"]

    # 清空这一天：记录和截图一起删
    day = first["at"][:10]
    shots = client.app.state.studio.app.storage.root / day
    assert shots.is_dir()
    assert client.delete(f"/api/audit/days/{day}").json() == {"deleted": 3}
    assert client.get("/api/audit").json()["entries"] == [] and not shots.exists()


def test_run_waits_while_user_is_moving_and_can_be_cancelled(client):
    """你一直在动鼠标：任务停在「排队」不开始；点取消后收到「完成：已取消」，按钮能恢复。"""
    d = new_flow(client)
    client.app.state.studio.run_idle_sec = 2
    client.activity.idle = 0  # 用户正在动鼠标
    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{d['id']}/run", json={"dry_run": True})
        queued = ws.receive_json()
        assert queued["state"] == "queued" and queued["idle_sec"] == 2
        assert client.get("/api/status").json()["busy"] is True
        wait = ws.receive_json()  # 等你停手：推剩余秒数
        assert wait["type"] == "run_wait" and wait["remaining"] == 2 and wait["total"] == 2
        client.post("/api/panic")
        done = ws.receive_json()
        while done["type"] == "run_wait":
            done = ws.receive_json()
    assert done["state"] == "done" and done["status"] == "cancelled"
    assert client.get("/api/status").json()["busy"] is False
    assert [c for c in client.io.calls if c[0] != "chime"] == []  # 一下都没动（只响了一声「开始」）


def test_panic_hotkey_tells_once_without_zero_count(client):
    """按急停只提示一句「已急停」：没有排队任务就不提「取消了 0 个」，用的是提示样式，不是报错。"""
    with client.websocket_connect(WS) as ws:
        client.hotkeys.press("ctrl+shift+alt+.")
        ev = ws.receive_json()
        while ev["type"] != "toast":
            ev = ws.receive_json()
    assert ev["text"] == "已急停" and ev["kind"] == "info" and "error" not in ev


def test_run_reports_running_once_user_is_idle(client):
    d = new_flow(client)
    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{d['id']}/run", json={"dry_run": True})
        states = []
        while not states or states[-1] != "done":
            ev = ws.receive_json()
            if ev["type"] == "run_state":
                states.append(ev["state"])
    assert states == ["queued", "running", "done"]


def test_hotkey_settings(client, tmp_path):
    """设置 → 快捷键：检查冲突、有冲突不让存、存了写进 config.toml 并立即按新键生效。"""
    r = client.get("/api/hotkeys").json()
    assert [(i["name"], i["combo"], i["default"]) for i in r["items"]] == [
        ("record", "alt+r", "alt+r"), ("dry_run", "alt+t", "alt+t"),
        ("panic", "ctrl+shift+alt+.", "ctrl+shift+alt+.")]

    def check(combo, name="record", other=None):
        return client.post("/api/hotkeys/check", json={"name": name, "combo": combo, "other": other}).json()

    assert check("ctrl+alt+f10")["status"] == "ok"
    assert check("ctrl+alt+f9")["status"] == "taken"
    assert check("ctrl+v")["status"] == "reserved"
    assert check("ctrl+shift+alt+.")["status"] == "duplicate"
    assert check("ctrl+shift+alt+.", other="ctrl+alt+f12")["status"] == "ok"  # 另一个也正在改
    assert check("alt+r")["status"] == "ok"  # 正在用的

    assert client.put("/api/hotkeys", json={"record": "ctrl+alt+f9"}).status_code == 400
    assert not (tmp_path / "config.toml").exists()

    r = client.put("/api/hotkeys", json={"record": "Ctrl+Alt+F10"}).json()
    assert r["items"][0]["combo"] == "ctrl+alt+f10"
    assert 'record_hotkey = "ctrl+alt+f10"' in (tmp_path / "config.toml").read_text(encoding="utf-8")
    assert client.get("/api/status").json()["record_hotkey"] == "ctrl+alt+f10"
    assert sorted(client.hotkeys.bound) == ["alt+t", "ctrl+alt+f10", "ctrl+shift+alt+."]

    # 新键马上能用：按一下开始录制
    d = new_flow(client)
    client.post("/api/current", json={"flow_id": d["id"]})
    client.hotkeys.press("ctrl+alt+f10")
    st = client.app.state.studio
    for _ in range(100):
        if st.recording:
            break
        threading.Event().wait(0.02)
    assert st.recording is not None
    client.post("/api/record/stop")


def test_taken_hotkey_falls_back_and_tells_ui(tmp_path):
    """启动时配置的键被占用：自动换备选，状态里带上说明。"""
    io = FakeIO(lambda: screen_with(pattern()))
    data = tmp_path / "user_data"
    storage = ScreenshotStorage(data / "screenshots")
    audit = SqliteAuditStore(connect(data / "state.db"))
    executor = Executor(FakeActivity(), poll_interval=0.01)
    app = App(config=win_config(data), io=io, activity=executor.activity,
              storage=storage, audit=audit, runner=Runner(io, storage, audit), executor=executor,
              listen=fake_listen, wait_click=fake_clicks(),
              hotkeys=HotkeyManager(FakeHotkeys(taken={"alt+r"}), platform="win32"))
    with TestClient(create_app(app), base_url="http://127.0.0.1:9999") as c:
        s = c.get("/api/status").json()
        assert s["record_hotkey"] == "shift+alt+r"
        assert len(s["hotkey_notes"]) == 1 and "shift+alt+r" in s["hotkey_notes"][0]
    executor.shutdown()


def test_run_countdown_restarts_when_user_moves(client):
    """倒计时：剩余秒数随你停手的时间减少；你一动就回到满值；停够了就开始。"""
    d = new_flow(client)
    client.app.state.studio.run_idle_sec = 2
    client.activity.idle = 0
    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{d['id']}/run", json={"dry_run": True})

        def next_wait():
            while True:
                ev = ws.receive_json()
                if ev["type"] == "run_wait":
                    return ev["remaining"]

        assert next_wait() == 2
        client.activity.idle = 1.5  # 停手 1.5 秒
        while next_wait() != 0.5:
            pass
        client.activity.idle = 0.2  # 又动了一下：重新计时
        while next_wait() != 1.8:
            pass
        client.activity.idle = 10  # 停够了
        while True:
            ev = ws.receive_json()
            if ev["type"] == "run_state" and ev["state"] == "running":
                break
        while ev.get("state") != "done":
            ev = ws.receive_json()


def test_dry_run_hotkey_runs_current_flow(client):
    """在目标窗口里按 Alt+T：空跑界面上当前打开的流程（用界面上填的变量），不用切回 studio。"""
    from cyber_worker.studio.routes.run import hotkey_dry_run

    st = client.app.state.studio
    assert client.get("/api/status").json()["dry_run_hotkey"] == "alt+t"
    with client.websocket_connect(WS) as ws:
        hotkey_dry_run(st)  # 还没选流程
        assert "先在页面上打开一个流程" in ws.receive_json()["text"]

        d = new_flow(client)
        sc = d["flow"]
        sc["steps"] = [{"id": "s01", "action": "type", "text": "{评论}"}]
        sc["variables"] = ["评论"]
        client.put(f"/api/flows/{d['id']}/detail", json=sc)
        client.post("/api/current", json={"flow_id": d["id"]})
        hotkey_dry_run(st)  # 变量没填
        assert "填变量：评论" in ws.receive_json()["text"]

        client.post("/api/current", json={"flow_id": d["id"], "variables": {"评论": "好看"}})
        hotkey_dry_run(st)
        hotkey_dry_run(st)  # 连按：正在跑，不再排一次
        events = []
        while not (events and events[-1].get("state") == "done"):
            events.append(ws.receive_json())
    states = [e["state"] for e in events if e["type"] == "run_state"]
    assert states == ["queued", "running", "done"]
    assert all(e["dry_run"] for e in events if e["type"] == "run_state" and "dry_run" in e)
    assert any(e["type"] == "toast" and "正在执行" in e["text"] for e in events)
    assert client.io.calls.count(("chime", "start")) == 1  # 连按的第二下没跑，也不响


def test_every_run_chimes_once(client):
    """点「空跑」「执行」按钮（Ctrl+Enter 也是点按钮）和按快捷键一样：开跑时响一声。"""
    d = new_flow(client)
    for dry in (True, False):
        with client.websocket_connect(WS) as ws:
            client.post(f"/api/flows/{d['id']}/run", json={"dry_run": dry})
            while ws.receive_json().get("state") != "done":
                pass
    assert client.io.calls.count(("chime", "start")) == 2


def test_dry_run_hotkey_hands_unsaved_edits_to_the_page(client):
    """页面上有没保存的修改（比如刚把输入法按键改成「你好」）：快捷键交给那个页面去跑，
    它会先写回再跑；不能直接跑磁盘上的旧版本。"""
    from cyber_worker.studio.routes.run import hotkey_dry_run

    st = client.app.state.studio
    d = new_flow(client)
    with client.websocket_connect(WS) as ws:
        client.post("/api/current", json={"flow_id": d["id"], "dirty": True, "page": "tab-1"})
        hotkey_dry_run(st)
        ev = ws.receive_json()
        assert ev == {"type": "dry_run_request", "flow_id": d["id"], "page": "tab-1"}
        assert not st.app.executor.busy  # 服务端自己没跑
        assert ("chime", "start") not in client.io.calls  # 那个页面开跑时才响，不然要响两次

        # 保存后（或页面关掉时撤回）又直接跑文件
        client.post("/api/current", json={"flow_id": d["id"], "dirty": False, "page": "tab-1"})
        hotkey_dry_run(st)
        events = []
        while not (events and events[-1].get("state") == "done"):
            events.append(ws.receive_json())
    assert not any(e["type"] == "dry_run_request" for e in events)


def test_chimes_can_be_switched_off(client, tmp_path):
    """设置里关掉「录制提示音」「执行提示音」：录制开始 / 停止、空跑都不再响；立即生效，写进 config.toml。"""
    assert client.get("/api/settings").json()["assistant_sounds"] is True  # 默认开
    r = client.patch("/api/settings", json={"assistant_sounds": False}).json()
    assert r["assistant_sounds"] is False and r["play_sounds"] is True  # 和操作音效各管各的
    assert "assistant_sounds = false" in (tmp_path / "config.toml").read_text(encoding="utf-8")
    r = client.patch("/api/settings", json={"record_chime": False, "run_chime": False}).json()
    assert r["record_chime"] is False and r["run_chime"] is False
    assert "record_chime = false" in (tmp_path / "config.toml").read_text(encoding="utf-8")

    d = new_flow(client)
    client.post("/api/record/start", json={"flow_id": d["id"], "record_delays": False})
    client.post("/api/record/stop")
    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{d['id']}/run", json={"dry_run": True})
        while ws.receive_json().get("state") != "done":
            pass
    assert [c for c in client.io.calls if c[0] == "chime"] == []

    # 只开回录制提示音：录制响，空跑照样不响
    client.patch("/api/settings", json={"record_chime": True})
    client.post("/api/record/start", json={"flow_id": d["id"], "record_delays": False})
    client.post("/api/record/stop")
    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{d['id']}/run", json={"dry_run": True})
        while ws.receive_json().get("state") != "done":
            pass
    assert [c for c in client.io.calls if c[0] == "chime"] == [("chime", "start"), ("chime", "stop")]


def test_apps_list_flows_with_their_last_run(client):
    """应用页：每个应用（流程库里的平台目录）列出它的流程，带说明、几步、变量、最近一次运行；应用带上今天运行了几次、失败几次。"""
    d = new_flow(client)
    client.post("/api/record/start", json={"flow_id": d["id"], "record_delays": False})
    client.post("/api/record/stop")
    sid = client.post(f"/api/flows/{d['id']}/commit").json()["id"]
    flow = client.get(f"/api/flows/{sid}/detail").json()["flow"]
    flow["description"] = "在群里发一条消息"
    client.put(f"/api/flows/{sid}/detail", json=flow)

    (app,) = client.get("/api/apps").json()
    (m,) = app["flows"]
    assert app["platform"] == "demo" and app["title"] == "Demo"
    assert m["id"] == sid and m["description"] == "在群里发一条消息" and m["last"] is None
    assert m["steps"] >= 2 and app["today"] == {"runs": 0, "bad": 0, "done": 0}

    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{sid}/run", json={"dry_run": True})
        while ws.receive_json().get("state") != "done":
            pass
    (app,) = client.get("/api/apps").json()
    last = app["flows"][0]["last"]
    assert last["dry_run"] and not last["bad"] and app["today"]["runs"] == 1
    assert app["today"]["done"] == 0  # 空跑不算干完活
    assert client.get("/apps").status_code == 200

    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{sid}/run", json={"dry_run": False})
        while ws.receive_json().get("state") != "done":
            pass
    (app,) = client.get("/api/apps").json()
    assert app["today"]["runs"] == 2 and app["today"]["bad"] == 0 and app["today"]["done"] == 1


def test_rename_from_the_app_page_keeps_run_history(client):
    """卡片上改名、写说明：重名自动加 -2；以前的运行记录跟着改名，卡片上「最近一次」不会变成「还没跑过」。
    在编辑器的流程设置里改名也一样。"""
    a = client.post(f"/api/flows/{new_flow(client, 'chat')['id']}/commit").json()["id"]
    b = client.post(f"/api/flows/{new_flow(client, 'other')['id']}/commit").json()["id"]
    client.post("/api/record/start", json={"flow_id": a, "record_delays": False})  # 有步骤，空跑才有记录
    client.post("/api/record/stop")
    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{a}/run", json={"dry_run": True})
        while ws.receive_json().get("state") != "done":
            pass

    r = client.patch(f"/api/flows/{a}/meta", json={"name": "群聊天", "description": "在群里发一条消息"}).json()
    assert r == {"name": "群聊天", "description": "在群里发一条消息"}
    flows = {m["id"]: m for m in client.get("/api/apps").json()[0]["flows"]}
    assert flows[a]["name"] == "群聊天" and flows[a]["last"] is not None  # 历史跟过来了

    assert client.patch(f"/api/flows/{b}/meta", json={"name": "群聊天"}).json()["name"] == "群聊天-2"
    assert client.patch(f"/api/flows/{b}/meta", json={"name": "  "}).json()["name"] == "群聊天-2"  # 空的不改

    flow = client.get(f"/api/flows/{a}/detail").json()["flow"]
    flow["name"] = "发群消息"
    client.put(f"/api/flows/{a}/detail", json=flow)
    flows = {m["id"]: m for m in client.get("/api/apps").json()[0]["flows"]}
    assert flows[a]["name"] == "发群消息" and flows[a]["last"] is not None


def test_audit_says_which_app_each_run_belongs_to(client):
    """审计记录带上应用：新的运行直接记下应用；没记应用的旧记录按流程名认，流程名在好几个应用里都有就不猜。
    可以按应用 / 应用里的某个流程筛选；改名只改这个应用的记录；应用页的「最近一次」也按应用对。"""
    from datetime import datetime

    from cyber_worker.flow.audit.logger import AuditEntry, StepStatus

    sid = client.post(f"/api/flows/{new_flow(client, '群聊天')['id']}/commit").json()["id"]
    other = client.post("/api/flows", json={"platform": "wx", "name": "群聊天", "app": "WeChat",
                                              "width": 400, "height": 300}).json()["id"]
    other = client.post(f"/api/flows/{other}/commit").json()["id"]
    client.post("/api/flows", json={"platform": "wx", "name": "回复", "app": "WeChat", "width": 400, "height": 300})
    only = client.post(f"/api/flows/{client.get('/api/flows').json()[0]['id']}/commit").json()["id"]
    client.post("/api/record/start", json={"flow_id": sid, "record_delays": False})
    client.post("/api/record/stop")
    with client.websocket_connect(WS) as ws:
        client.post(f"/api/flows/{sid}/run", json={"dry_run": True})
        while ws.receive_json().get("state") != "done":
            pass
    now = datetime.now()
    client.audit.write(AuditEntry("old1", now, "回复", "s01", "click", StepStatus.OK))  # 旧记录：只有 wx 有「回复」
    client.audit.write(AuditEntry("old2", now, "群聊天", "s01", "click", StepStatus.OK))  # 两个应用都有：认不出

    day = now.date().isoformat()
    data = client.get(f"/api/audit?day={day}").json()
    by_run = {e["run_id"]: e for e in data["entries"]}
    new = next(e for e in data["entries"] if e["run_id"] not in ("old1", "old2"))
    assert (new["platform"], new["platform_title"], new["flow_id"]) == ("demo", "Demo", sid)
    assert (by_run["old1"]["platform"], by_run["old1"]["platform_title"], by_run["old1"]["flow_id"]) == ("wx", "WeChat", only)
    assert by_run["old2"]["platform"] is None and by_run["old2"]["flow_id"] is None
    assert {(m["platform"], m["flow"], m["runs"]) for m in data["flows"]} == {
        ("demo", "群聊天", 1), ("wx", "回复", 1), (None, "群聊天", 1)}
    assert client.get("/api/audit/days").json() == [{"day": day, "runs": 3, "bad": 0}]

    only_demo = client.get(f"/api/audit?day={day}&platform=demo").json()
    assert {e["run_id"] for e in only_demo["entries"]} == {new["run_id"]}
    assert len(only_demo["flows"]) == 3  # 下拉的选项不受筛选影响
    assert {e["run_id"] for e in client.get(f"/api/audit?day={day}&platform=wx&flow=回复").json()["entries"]} == {"old1"}
    assert {e["run_id"] for e in client.get(f"/api/audit?day={day}&platform=&flow=群聊天").json()["entries"]} == {"old2"}

    apps = {a["platform"]: a for a in client.get("/api/apps").json()}
    assert apps["demo"]["flows"][0]["last"] is not None and apps["demo"]["today"]["runs"] == 1
    wx = {m["id"]: m for m in apps["wx"]["flows"]}
    assert wx[other]["last"] is None and wx[only]["last"] is not None  # 同名的「群聊天」不会认成 wx 的

    client.patch(f"/api/flows/{other}/meta", json={"name": "微信群"})  # 改 wx 的：demo 的记录不动
    entries = client.get(f"/api/audit?day={day}").json()["entries"]
    assert {e["flow"] for e in entries if e["run_id"] == new["run_id"]} == {"群聊天"}


def test_a_stuck_shutdown_step_is_skipped(monkeypatch):
    import threading
    import time

    from cyber_worker.studio import server
    monkeypatch.setattr(server, "SHUTDOWN_STEP", 0.2)
    hold, began = threading.Event(), time.monotonic()
    server._bounded("卡住的", hold.wait)          # 一直等的收尾：过时限就跳过
    server._bounded("出错的", lambda: 1 / 0)      # 出错的：记一笔，接着做
    assert time.monotonic() - began < 1.5
    hold.set()
