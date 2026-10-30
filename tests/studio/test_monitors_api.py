"""studio 里的监控：应用页的监控卡片、监控详情、改设置、暂停 / 继续、全部暂停、删除。"""

import random

import pytest
from fakes import FakeActivity, FakeHotkeys, FakeIO
from fastapi.testclient import TestClient
from helpers import screen_with

from cyber_worker.adapters.monitors import MonitorConfig, ScreenWatch, load_monitor, save_monitor
from cyber_worker.bootstrap import App
from cyber_worker.config import Config, PathsConfig
from cyber_worker.engine.monitor import MonitorLoop
from cyber_worker.engine.ports.monitor import MonitorRun, Piece
from cyber_worker.flow.executor import Executor
from cyber_worker.flow.io.hotkeys import HotkeyManager
from cyber_worker.flow.runner import Runner
from cyber_worker.flow.schema import Click, Flow, Read, Window
from cyber_worker.flow.screenshot.storage import ScreenshotStorage, write_image
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.monitor_store import SqliteMonitorStore
from cyber_worker.studio.server import create_app


def flow(path, name, steps, variables=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    Flow(name=name, window=Window(app="QQ", width=400, height=300), variables=list(variables), steps=steps).dump(path)


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "user_data"
    flows = data / "platforms" / "qq" / "flows"
    flow(flows / "read.yaml", "读群消息", [Read(id="s01", x=0, y=0, w=100, h=100)], ["群名"])
    flow(flows / "send.yaml", "群里发消息", [Click(id="s01", x=1, y=1, sends=True)])
    save_monitor(data / "platforms" / "qq", "hiking",
                 MonitorConfig(name="徒步群 · 新消息", flow="read", inputs={"群名": "徒步群"}))
    io = FakeIO(lambda: screen_with(None))
    conn = connect(data / "state.db")
    audit, store = SqliteAuditStore(conn), SqliteMonitorStore(conn)
    storage = ScreenshotStorage(data / "screenshots")
    executor = Executor(FakeActivity(), poll_interval=0.01)
    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    app = App(config=Config(paths=PathsConfig(user_data=data)), io=io, activity=executor.activity, storage=storage,
              audit=audit, runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None),
              executor=executor, listen=lambda b, s: s.wait(), wait_click=lambda t: None,
              hotkeys=HotkeyManager(FakeHotkeys()), config_path=tmp_path / "config.toml")
    app.monitor = MonitorLoop(ScreenWatch(app.platforms_dir, io, lambda *a: None, data / "signals"), store)
    store.add("qq/hiking", MonitorRun("2026-10-30T09:00:00", True, first=True, tail=["a"]))
    store.add("qq/hiking", MonitorRun("2026-10-30T10:00:00", True, new=[Piece("text", "阿紫：路线有吗")], matched="a",
                                      tail=["a", "阿紫：路线有吗"]))
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
        app.monitor.stop()  # 后台别真的转：测试里手动调
        yield c, app, store, data, tmp_path
    executor.shutdown()


def test_apps_carry_monitors_and_flow_badges(env):
    c, *_ = env
    [qq] = c.get("/api/apps").json()
    [m] = qq["monitors"]
    assert (m["key"], m["flow_name"], m["status"], m["latest"], m["signal"]) == (
        "qq/hiking", "读群消息", "watching", "阿紫：路线有吗", False)
    flows = {f["name"]: f for f in qq["flows"]}
    assert flows["读群消息"]["monitors"] == 1 and not flows["读群消息"]["sends"]
    assert flows["群里发消息"]["monitors"] == 0 and flows["群里发消息"]["sends"]


def test_detail(env):
    c, *_ = env
    d = c.get("/api/monitors/qq/hiking").json()
    assert d["app_title"] == "QQ" and d["config"]["inputs"] == {"群名": "徒步群"}
    assert [r["matched"] for r in d["runs"]] == ["a", ""] and d["runs"][0]["new"] == [{"kind": "text", "text": "阿紫：路线有吗"}]
    assert [f["name"] for f in d["flows"]] == ["读群消息"]  # 会发送的不能拿来监控
    assert c.get("/api/monitors/qq/nope").status_code == 404
    assert c.get("/api/monitors/..%2F..%2Fx/y").status_code == 404


def test_changing_what_it_reads_forgets_where_it_was(env):
    c, _, store, data, _ = env
    d = c.patch("/api/monitors/qq/hiking", json={"name": "徒步群"}).json()
    assert d["summary"]["name"] == "徒步群" and store.tail("qq/hiking") is not None  # 只改名字：读到哪了还在
    c.patch("/api/monitors/qq/hiking", json={"inputs": {"群名": "家人群"}})
    assert store.tail("qq/hiking") is None
    assert load_monitor(data / "platforms/qq/monitors/hiking.yaml").inputs == {"群名": "家人群"}


def test_pause_and_resume(env):
    c, _, store, data, _ = env
    d = c.post("/api/monitors/qq/hiking/pause", json={"paused": True}).json()
    assert d["summary"]["status"] == "paused" and store.tail("qq/hiking") is not None
    c.post("/api/monitors/qq/hiking/pause", json={"paused": False})
    assert store.tail("qq/hiking") is None  # 继续：暂停期间的不算新的，下次只记下现在的
    assert not load_monitor(data / "platforms/qq/monitors/hiking.yaml").paused


def test_pause_all_is_remembered(env):
    c, app, _, _, tmp_path = env
    assert c.get("/api/monitors/status").json() == {"watching": 1, "paused": False}
    assert c.put("/api/monitors/status", json={"paused": True}).json() == {"watching": 1, "paused": True}
    assert app.monitor.paused and Config.load(tmp_path / "config.toml").monitor.paused


def test_delete(env):
    c, _, store, data, _ = env
    assert c.delete("/api/monitors/qq/hiking").json() == {"removed": "qq/hiking"}
    assert not (data / "platforms/qq/monitors/hiking.yaml").exists() and store.last("qq/hiking") is None
    assert (data / "platforms/qq/flows/read.yaml").exists()  # 流程不动
    assert c.get("/api/apps").json()[0]["monitors"] == []


def test_flow_used_by_monitors_cannot_be_deleted(env):
    c, *_ = env
    r = c.delete("/api/flows/qq/flows/read.yaml/detail")
    assert r.status_code == 409 and "有 1 个监控在用这个流程（徒步群 · 新消息）" in r.json()["detail"]
    assert c.delete("/api/flows/qq/flows/send.yaml/detail").status_code == 200


def test_pack_carries_monitors_and_renames_their_flow(env):
    """导出的应用包带着监控；导入时流程重名改成 -2，监控跟着指向改了名的那个。"""
    c, _, _, data, _ = env
    pack = c.get("/api/packs/qq").content
    (data / "platforms/qq/monitors/hiking.yaml").unlink()
    c.post("/api/packs", content=pack)
    assert load_monitor(data / "platforms/qq/monitors/hiking.yaml").flow == "read-2"


def test_read_step_replaces_the_last_one(env):
    """框好要读的那块：放到流程最后（前面垫 1 秒）；回到上一步重新框，换掉上次放的。"""
    c, _, _, data, _ = env
    flows = data / "platforms/qq/flows"
    flow(flows / "open.yaml", "读徒步群", [Click(id="s01", x=150, y=120, sends=True)])  # 录制时猜成了发送
    body = {"flow_id": "qq/flows/open.yaml", "x": 0, "y": 40, "w": 400, "h": 200, "new_at": "top", "win": "main"}
    assert c.post("/api/monitors/read-step", json=body).json() == {"stem": "open", "read_only": False}
    c.post("/api/monitors/read-step", json={**body, "new_at": "any", "y": 50})
    steps = Flow.load(flows / "open.yaml").steps
    assert [s.action for s in steps] == ["click", "wait", "read"]
    assert (steps[2].new_at, steps[2].y, steps[2].win) == ("any", 50, None)
    assert not steps[0].sends


def test_read_every_few_seconds_only_for_a_window_that_stays_open(env):
    c, _, _, data, _ = env
    assert c.post("/api/monitors", json={"app": "qq", "name": "直播弹幕", "flow": "read", "every_seconds": 10}).status_code == 200
    flow(data / "platforms/qq/flows/open.yaml", "读徒步群", [Click(id="s01", x=1, y=1), Read(id="s02", x=0, y=0, w=9, h=9)])
    r = c.post("/api/monitors", json={"app": "qq", "name": "x", "flow": "open", "every_seconds": 10})
    assert r.status_code == 400 and "一直开着的窗口" in r.json()["detail"]


def test_switch_to_read_every_few_seconds_and_back(env):
    """详情页里改成「一直读」：只给只读的流程；改回定时就不一直读了。"""
    c, _, _, data, _ = env
    d = c.patch("/api/monitors/qq/hiking", json={"every_seconds": 20}).json()
    assert d["config"]["every_seconds"] == 20 and d["summary"]["every_seconds"] == 20
    d = c.patch("/api/monitors/qq/hiking", json={"every_seconds": None, "no_signal": True}).json()
    assert d["config"]["every_seconds"] is None
    flow(data / "platforms/qq/flows/open.yaml", "读徒步群", [Click(id="s01", x=1, y=1), Read(id="s02", x=0, y=0, w=9, h=9)])
    c.patch("/api/monitors/qq/hiking", json={"flow": "open"})
    r = c.patch("/api/monitors/qq/hiking", json={"every_seconds": 20})
    assert r.status_code == 400 and "一直开着的窗口" in r.json()["detail"]


def test_new_monitor_without_flows_has_no_window(env):
    c, _, _, data, _ = env
    (data / "platforms/empty").mkdir()
    assert c.get("/api/monitors/new", params={"app": "empty"}).json()["window"] is None  # 退回「点一下目标窗口」


def test_monitor_page_is_served(env):
    c, *_ = env
    r = c.get("/monitor?key=qq/hiking")
    assert r.status_code == 200 and "monitor.js" in r.text


def test_add_a_monitor(env):
    """加一个监控：只能用带「读取」、不会发送的流程；录的时候点的第一行猜成信号区域；建好第一次读只记下。"""
    c, _, store, data, _ = env
    flows = data / "platforms/qq/flows"
    flow(flows / "chat.yaml", "读徒步群", [Click(id="s01", x=150, y=120, shot="chat.shots/s01.png"),
                                         Read(id="s02", x=0, y=40, w=400, h=200)])
    write_image(flows / "chat.shots/s01.png", screen_with(None))
    info = c.get("/api/monitors/new", params={"app": "qq"}).json()
    assert info["app_title"] == "QQ" and {f["name"] for f in info["flows"]} == {"读群消息", "读徒步群"} and info["signal"] is None
    assert info["window"] == {"app": "QQ", "match_title": None, "width": 400, "height": 300}  # 录新的直接用它，不用点窗口
    info = c.get("/api/monitors/new", params={"app": "qq", "flow": "chat"}).json()
    assert info["signal"]["region"] == {"x": 70, "y": 92, "w": 330, "h": 56}  # 点的那一行，盖到窗口右边为止
    assert info["flow"]["read_only"] is False  # 要先点开：不能「一直读」
    assert c.get("/api/monitors/new", params={"app": "qq", "flow": "read"}).json()["flow"]["read_only"] is True
    assert c.get("/api/monitors/new", params={"app": "nope"}).status_code == 404

    assert c.post("/api/monitors", json={"app": "qq", "name": "x", "flow": "send"}).status_code == 400  # 会发送
    r = c.post("/api/monitors", json={"app": "qq", "name": "徒步群 · 新消息", "flow": "chat",
                                      "signal": info["signal"]["region"]}).json()
    assert r == {"key": "qq/徒步群-新消息"}  # 文件名从名字来
    assert c.post("/api/monitors", json={"app": "qq", "name": "徒步群 · 新消息", "flow": "chat"}).json() == {
        "key": "qq/徒步群-新消息-2"}  # 重名：加 -2
    cfg = load_monitor(data / "platforms/qq/monitors/徒步群-新消息.yaml")
    assert cfg.flow == "chat" and cfg.signal.w == 330 and store.last(r["key"]) is None
