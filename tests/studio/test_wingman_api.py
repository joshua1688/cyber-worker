"""代聊开始时自己建监控（照开着的窗口，不用录），撤销连监控一起删；代聊栏列出留着的开头。"""
import random

import pytest
from fakes import FakeActivity, FakeHotkeys, FakeIO
from fastapi.testclient import TestClient
from helpers import pattern, screen_with
from studio_fakes import fake_clicks, fake_listen, win_config

from cyber_worker.bootstrap import App
from cyber_worker.flow.executor import Executor
from cyber_worker.flow.io.base import WindowInfo
from cyber_worker.flow.io.hotkeys import HotkeyManager
from cyber_worker.flow.runner import Runner
from cyber_worker.flow.schema import Flow
from cyber_worker.flow.screenshot.storage import ScreenshotStorage
from cyber_worker.flow.vision.ocr import TextBox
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


def start(c, **args):
    return c.post("/api/commands/run", json={"id": "wingman.start", "args": {"who": "小林", **args}})


MAIN = [WindowInfo("WeChat", "微信", 900, 640), WindowInfo("WeChat", "", 300, 200)]


@pytest.mark.parametrize("chat", [MAIN], indirect=True)
def test_starting_builds_a_monitor_on_the_main_window_that_opens_her_chat(chat):
    got = chat.app.state.studio.actions.run("wingman.start", {"who": "小林", "app": "微信", "goal": "约出来"})
    path = chat.data / "platforms" / "wechat" / "flows" / "和小林的聊天.yaml"
    flow = Flow.load(path)
    step = flow.steps[0]
    assert (flow.window.app, flow.window.title, step.find, flow.auto.on) == ("WeChat", None, "小林", True)
    assert step.w > 0 and step.h > 0 and (path.parent / flow.reference).is_file()
    assert chat.get("/api/review/wingman").json()["people"][0]["who"] == "小林"
    chat.post(f"/api/actions/undo/{got['card']['id']}")
    assert not path.exists() and chat.get("/api/review/wingman").json()["people"] == []


@pytest.mark.parametrize("chat", [[*MAIN, WindowInfo("WeChat", "小林", 500, 600)]], indirect=True)
def test_her_own_chat_window_is_read_without_clicking(chat):
    assert start(chat, app="wechat").status_code == 200
    flow = Flow.load(chat.data / "platforms" / "wechat" / "flows" / "和小林的聊天.yaml")
    assert (flow.window.title, flow.steps[0].find, flow.read_only) == ("小林", None, True)


@pytest.mark.parametrize("chat", [MAIN], indirect=True)
def test_no_app_or_app_not_open_says_what_to_do(chat):
    assert "哪个软件" in start(chat).json()["detail"]
    assert "没找到「QQ」开着的窗口" in start(chat, app="QQ").json()["detail"]
