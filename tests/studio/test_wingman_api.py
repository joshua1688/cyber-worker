"""代聊开始时自己建监控（照开着的窗口，不用录），撤销连监控一起删；代聊栏列出留着的开头。"""
import random

import pytest
from fakes import FakeActivity, FakeHotkeys, FakeIO
from fastapi.testclient import TestClient
from helpers import pattern, screen_with
from studio_fakes import fake_clicks, fake_listen, win_config

from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io.base import WindowInfo
from cyber_worker.automation.io.hotkeys import HotkeyManager
from cyber_worker.automation.runner import Runner
from cyber_worker.automation.schema import Workflow
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.bootstrap import App
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue
from cyber_worker.studio.server import create_app


class ChatIO(FakeIO):
    def __init__(self, wins):
        super().__init__(lambda: screen_with(pattern()))
        self.wins = wins

    def list_windows(self):
        return self.wins


class Ocr:
    def read(self, img):
        return [TextBox("周末一般干嘛呀", 60, 120, 140, 20, 0.9), TextBox("在家躺着", 60, 200, 90, 20, 0.9)]


def make(tmp_path, wins):
    io = ChatIO(wins)
    data = tmp_path / "user_data"
    conn = connect(data / "state.db")
    storage, audit = ScreenshotStorage(data / "screenshots"), SqliteAuditStore(conn)
    executor = Executor(FakeActivity(), poll_interval=0.01)
    app = App(config=win_config(data), io=io, activity=executor.activity, storage=storage, audit=audit,
              runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None, ocr=Ocr()),
              executor=executor, listen=fake_listen, wait_click=fake_clicks(),
              hotkeys=HotkeyManager(FakeHotkeys(), platform="win32"), config_path=tmp_path / "config.toml")
    app.review, app.wingman_store = SqliteReviewQueue(conn), SqliteRecordStore(conn, "wingman")
    return app, executor


@pytest.fixture
def chat(tmp_path, request):
    app, executor = make(tmp_path, request.param)
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
        c.data = tmp_path / "user_data"
        yield c
    executor.shutdown()


@pytest.fixture(autouse=True)
def no_phone(monkeypatch):
    """测试不碰真接着的手机。"""
    from cyber_worker.automation.io.android import adb
    monkeypatch.setattr(adb, "connected_devices", lambda: [])


def start(c, **args):
    return c.post("/api/commands/run", json={"id": "wingman.start", "args": {"who": "小林", "until": "聊熟了", **args}})


MAIN = [WindowInfo("WeChat", "微信", 900, 640), WindowInfo("WeChat", "", 300, 200)]


@pytest.mark.parametrize("chat", [MAIN], indirect=True)
def test_starting_builds_a_monitor_on_the_main_window_that_opens_her_chat(chat):
    got = chat.app.state.studio.actions.run("wingman.start", {"who": "小林", "app": "微信", "goal": "约出来", "until": "约见面"})
    path = chat.data / "platforms" / "wechat" / "workflows" / "和小林的聊天.yaml"
    workflow = Workflow.load(path)
    step = workflow.steps[0]
    assert (workflow.window.app, workflow.window.title, step.find, workflow.auto.on) == ("WeChat", None, "小林", True)
    assert step.w > 0 and step.h > 0 and (path.parent / workflow.reference).is_file()
    assert chat.get("/api/review/wingman").json()["people"][0]["who"] == "小林"
    chat.post(f"/api/actions/undo/{got['card']['id']}")
    assert not path.exists() and chat.get("/api/review/wingman").json()["people"] == []


@pytest.mark.parametrize("chat", [[*MAIN, WindowInfo("WeChat", "小林", 500, 600)]], indirect=True)
def test_her_own_chat_window_is_read_without_clicking(chat):
    assert start(chat, app="wechat").status_code == 200
    workflow = Workflow.load(chat.data / "platforms" / "wechat" / "workflows" / "和小林的聊天.yaml")
    assert (workflow.window.title, workflow.steps[0].find, workflow.read_only) == ("小林", None, True)


@pytest.mark.parametrize("chat", [MAIN], indirect=True)
def test_no_app_or_app_not_open_says_what_to_do(chat):
    assert "哪个软件" in start(chat).json()["detail"]
    assert "没找到「QQ」开着的窗口" in start(chat, app="QQ").json()["detail"]


def test_the_first_read_reaches_the_drafter(tmp_path):
    """第一次读到的也交给写回复的那一步：她最后一句可能还没回。"""
    import threading
    from types import SimpleNamespace

    from cyber_worker.engine.ports.monitor import MonitorRun
    app, executor = make(tmp_path, MAIN)
    app.monitor = SimpleNamespace(watch=SimpleNamespace(monitors=lambda: [SimpleNamespace(key="k")]),
                                  on_run=None, on_state=None, start=lambda: None, stop=lambda: None, close=lambda: None)
    api, got, done = create_app(app, run_idle_sec=0), [], threading.Event()
    api.state.studio.drafter = SimpleNamespace(handle=lambda spec, run: (got.append(run), done.set()))
    with TestClient(api, base_url="http://127.0.0.1:9999"):
        app.monitor.on_run("k", MonitorRun("t", True, first=True))
        assert done.wait(2) and got[0].first
    executor.shutdown()


def test_starting_and_resuming_read_the_chat_afresh():
    from types import SimpleNamespace

    from cyber_worker.studio.commands.wingman import read_afresh
    gone, again = [], []
    specs = [SimpleNamespace(name="和小林的聊天", key="a"), SimpleNamespace(name="家庭群", key="b")]
    loop = SimpleNamespace(watch=SimpleNamespace(monitors=lambda: specs), read_afresh=gone.append)
    st = SimpleNamespace(app=SimpleNamespace(monitor=loop), drafter=SimpleNamespace(forget=again.append))
    read_afresh(SimpleNamespace(st=st), "和小林的聊天")
    assert gone == ["a"] and again == ["a"]


@pytest.mark.parametrize("chat", [[]], indirect=True)
def test_recaps_are_listed_and_the_todo_can_be_ticked_off(chat):
    book = chat.app.state.studio.wingman
    book.start("小林")
    book.noted("小林", {"talked": "约了咖啡", "about": "养猫", "todo": "定下哪家店"})

    def run(cmd, **args):
        return chat.post("/api/commands/run", json={"id": cmd, "args": args})
    p = chat.get("/api/review/wingman").json()["people"][0]
    assert p["about"] == "养猫" and p["notes"][0]["todo"] == "定下哪家店" and not p["notes"][0].get("done")
    got = run("wingman.done", who="小林", at=p["notes"][0]["at"]).json()
    assert chat.get("/api/review/wingman").json()["people"][0]["notes"][0]["done"]
    assert run("wingman.done", who="小林").status_code == 409
    run("action.undo", id=got["undo"])
    assert not chat.get("/api/review/wingman").json()["people"][0]["notes"][0]["done"]
    shown = p["notes"][0]["at"][:16].replace("T", " ")                # 助手照列表里写的时间
    assert run("wingman.done", who="小林", at=shown).status_code == 200
