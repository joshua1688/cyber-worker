"""studio 里的自动运行：应用页卡片上的情况、编辑器「运行」里每次读到了什么、现在读一次、取消这次、全部暂停，
工作流设置里打开 / 关掉 / 再打开（读到哪了清掉）、导入别人的包时先关着。"""

import random
import time

import pytest
from fakes import FakeActivity, FakeHotkeys, FakeIO
from fastapi.testclient import TestClient
from helpers import screen_with

from cyber_worker.adapters.monitors import ScreenWatch
from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io.hotkeys import HotkeyManager
from cyber_worker.automation.runner import Runner
from cyber_worker.automation.schema import AutoRun, Click, Read, TextTarget, Window, Workflow
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.bootstrap import App
from cyber_worker.config import Config, PathsConfig
from cyber_worker.engine.monitor import MonitorLoop
from cyber_worker.engine.ports.monitor import MonitorRun, Piece
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.monitor_store import SqliteMonitorStore
from cyber_worker.studio.server import create_app

READ_ID = "qq/workflows/read.yaml"


def workflow(path, name, steps, variables=(), auto=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    Workflow(name=name, window=Window(app="QQ", width=400, height=300), variables=list(variables), steps=steps,
         auto=auto).dump(path)


def read_steps():
    return [Click(id="s01", x=5, y=5, locate="text", text_target=TextTarget(text="{群名}")),
            Read(id="s02", x=0, y=0, w=100, h=100)]


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "user_data"
    workflows = data / "platforms" / "qq" / "workflows"
    workflow(workflows / "read.yaml", "读群消息", read_steps(), ["群名"],
         AutoRun(when="signal", var="群名", targets=["徒步群", "家人群"]))
    workflow(workflows / "send.yaml", "群里发消息", [Click(id="s01", x=1, y=1, sends=True)])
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
    store.add("qq/read#徒步群", MonitorRun("2026-10-30T09:00:00", True, first=True, tail=["a"]))
    store.add("qq/read#徒步群", MonitorRun("2026-10-30T10:00:00", True, new=[Piece("text", "阿紫：路线有吗")],
                                         matched="a", tail=["a", "阿紫：路线有吗"]))
    store.add("qq/read#家人群", MonitorRun("2026-10-30T10:05:00", False, "找不到「家人群」"))
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
        app.monitor.stop()  # 后台别真的转：测试里手动调
        app.monitor.asked = []  # 「现在读一次」：只记下来（idle = 等你停手几秒），不真去读
        app.monitor.read_now = lambda m, idle=None: app.monitor.asked.append((m.key, idle))
        yield c, app, store, data, tmp_path
    executor.shutdown()


def test_workflow_cards_say_what_auto_run_is_doing(env):
    c, *_ = env
    [qq] = c.get("/api/apps").json()
    workflows = {f["name"]: f for f in qq["workflows"]}
    a = workflows["读群消息"]["auto"]
    assert (a["on"], a["when"], a["targets"], a["latest"], a["status"]) == (True, "signal", ["徒步群", "家人群"],
                                                                         "阿紫：路线有吗", "error")
    assert a["last"]["at"] == "2026-10-30T10:05:00" and not a["last"]["ok"]  # 两个群里最近的一次
    assert workflows["群里发消息"]["auto"] is None


def test_runs_of_every_target_in_the_editor(env):
    c, *_ = env
    d = c.get(f"/api/monitors/workflow/{READ_ID}").json()
    assert [(r["at"][11:16], r["target"], r["ok"]) for r in d["runs"]] == [
        ("10:05", "家人群", False), ("10:00", "徒步群", True), ("09:00", "徒步群", True)]
    assert d["runs"][1]["new"] == [{"kind": "text", "text": "阿紫：路线有吗", "who": None}] and d["runs"][1]["matched"] == "a"
    assert c.get("/api/monitors/workflow/qq/workflows/nope.yaml").status_code == 404


def test_read_now_reads_each_target_or_one(env):
    """你自己点的「现在读一次」：和「执行」一样只等你停手几秒（测试里是 0）。"""
    c, app, *_ = env
    assert c.post(f"/api/monitors/workflow/{READ_ID}/read", json={}).json() == {"queued": 2}
    assert c.post(f"/api/monitors/workflow/{READ_ID}/read", json={"target": "家人群"}).json() == {"queued": 1}
    for _ in range(50):
        if len(app.monitor.asked) == 3:
            break
        time.sleep(0.02)
    assert sorted(app.monitor.asked) == [("qq/read#家人群", 0), ("qq/read#家人群", 0), ("qq/read#徒步群", 0)]
    r = c.post("/api/monitors/workflow/qq/workflows/send.yaml/read", json={})
    assert r.status_code == 400 and "自动运行" in r.json()["detail"]


def test_waiting_shows_and_can_be_cancelled(env):
    c, app, *_ = env
    assert c.post(f"/api/monitors/workflow/{READ_ID}/cancel").json() == {"cancelled": False, "snoozed": False}
    app.monitor._set("qq/read#家人群", {"wait": 95, "mine": False})  # 后台：该读了，等你停手
    assert c.get(f"/api/monitors/workflow/{READ_ID}").json()["states"] == {"家人群": {"wait": 95, "mine": False}}
    assert c.post(f"/api/monitors/workflow/{READ_ID}/cancel").json() == {"cancelled": True, "snoozed": True}
    assert c.get(f"/api/monitors/workflow/{READ_ID}").json()["states"] == {}


def test_turning_auto_run_back_on_forgets_where_it_was(env):
    """关着那阵的内容不算新的：再打开时读到哪了清掉，下次只记下现在的。只改别的设置不清。"""
    c, _, store, *_ = env
    d = c.get(f"/api/workflows/{READ_ID}/detail").json()["workflow"]
    d["auto"]["every_minutes"] = 30
    c.put(f"/api/workflows/{READ_ID}/detail", json=d)
    assert store.tail("qq/read#徒步群") is not None
    d["auto"]["on"] = False
    c.put(f"/api/workflows/{READ_ID}/detail", json=d)
    assert store.tail("qq/read#徒步群") is not None and c.get("/api/monitors/status").json()["watching"] == 0
    d["auto"]["on"] = True
    c.put(f"/api/workflows/{READ_ID}/detail", json=d)
    assert store.tail("qq/read#徒步群") is None
    assert Workflow.load(env[3] / "platforms/qq/workflows/read.yaml").auto.every_minutes == 30


def test_pause_all_is_remembered(env):
    c, app, _, _, tmp_path = env
    assert c.get("/api/monitors/status").json() == {"watching": 2, "paused": False}  # 一个群算一个
    assert c.put("/api/monitors/status", json={"paused": True}).json() == {"watching": 2, "paused": True}
    assert app.monitor.paused and Config.load(tmp_path / "config.toml").monitor.paused


def test_imported_workflows_dont_start_running_by_themselves(env):
    c, _, _, data, _ = env
    pack = c.get("/api/packs/qq").content
    r = c.post("/api/packs", content=pack).json()
    imported = [Workflow.load(data / "platforms" / i.split("/", 1)[0] / i.split("/", 1)[1]) for i in r["ids"]]
    [auto] = [f.auto for f in imported if f.auto]
    assert not auto.on and auto.targets == ["徒步群", "家人群"]


def test_monitor_page_is_gone(env):
    c, *_ = env
    assert c.get("/monitor").status_code == 404
