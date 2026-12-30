"""Shared fixtures and fakes for the studio API tests (tests/studio/test_studio_*.py)."""

import random
import threading

import pytest
from fakes import FakeActivity, FakeHotkeys, FakeIO
from fastapi.testclient import TestClient
from helpers import pattern, screen_with

from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io import hotkeys
from cyber_worker.automation.io.hotkeys import HotkeyManager
from cyber_worker.automation.runner import Runner
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.bootstrap import App
from cyber_worker.config import Config, ExecutorConfig, PathsConfig
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.studio.server import create_app

# 这里的快捷键都按 Windows 的规则检查（HotkeyManager(platform="win32")），默认急停键也要用 Windows 的：
# 默认值是按运行测试的机器取的，在 Mac 上是 ctrl+alt+cmd+.，按 Windows 的规则会被当成 Win 键组合拒绝
WIN_PANIC = "ctrl+alt+shift+."


@pytest.fixture(autouse=True)
def windows_hotkey_defaults(monkeypatch):
    monkeypatch.setitem(hotkeys.DEFAULTS, "panic", WIN_PANIC)
    monkeypatch.setitem(hotkeys.CANDIDATES, "panic", [WIN_PANIC, *hotkeys.CANDIDATES["panic"][1:]])


def win_config(data) -> Config:
    return Config(paths=PathsConfig(user_data=data), executor=ExecutorConfig(panic_hotkey=WIN_PANIC))


def fake_listen(builder, stop: threading.Event):
    """假录制：点一下输入框、打几个字、点「发送」，然后等停止。"""
    builder.on_click(120, 80, "left")
    for ch in "hi":
        builder.on_char(ch)
    builder.on_click(400, 300, "left")
    stop.wait()


def fake_clicks():
    """假的「下一次点击」：先点到 studio 自己（应被忽略），再点到目标窗口。"""
    clicks = iter([(-5, -5), (150, 100)])
    return lambda timeout: next(clicks, None)


WS = "ws://127.0.0.1:9999/ws"  # studio 只接受本机地址发来的请求（见 studio/guard.py）


@pytest.fixture
def client(tmp_path):
    # 画面上 (50, 40) 处有一块纹理，可以作为锚点
    io = FakeIO(lambda: screen_with(pattern()))
    data = tmp_path / "user_data"
    storage = ScreenshotStorage(data / "screenshots")
    audit = SqliteAuditStore(connect(data / "state.db"))
    executor = Executor(FakeActivity(), poll_interval=0.01)
    app = App(
        config=win_config(data), io=io, activity=executor.activity,
        storage=storage, audit=audit,
        runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None),
        executor=executor, listen=fake_listen, wait_click=fake_clicks(),
        hotkeys=HotkeyManager(FakeHotkeys(taken={"ctrl+alt+f9"}), platform="win32"),
        config_path=tmp_path / "config.toml",  # 改快捷键写到这里，不碰仓库里的 config.toml
    )
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
        c.io = io
        c.activity = executor.activity
        c.hotkeys = app.hotkeys.backend
        c.audit = audit
        yield c
    executor.shutdown()


def new_workflow(client, name="comment"):
    r = client.post("/api/workflows", json={"platform": "demo", "name": name, "app": "Demo",
                                          "width": 400, "height": 300})
    assert r.status_code == 200, r.text
    return r.json()


class FakeOcr:
    """认字：不管什么图都认出这几段（像素）。"""

    ready = True

    def __init__(self, *boxes):
        self.boxes = list(boxes)

    def load(self):
        pass

    def read(self, img):
        return self.boxes


def saved_with_anchor(client, name="comment"):
    sid = new_workflow(client, name)["id"]
    client.post(f"/api/workflows/{sid}/capture")
    client.post(f"/api/workflows/{sid}/anchors", json={"page": "页面1", "x": 50, "y": 40, "w": 40, "h": 30})
    return client.post(f"/api/workflows/{sid}/commit").json()


def _record_two_windows(client):
    """主窗口点一下，弹出的聊天窗口里打字、点发送。返回录完的结果。"""
    from cyber_worker.automation.io.base import WindowGeometry, WindowInfo

    chat = (WindowInfo("Demo", "My Sky", 300, 200), WindowGeometry(150, 80, 300, 200, 1.0))

    def listen(builder, stop):
        builder.on_click(120, 80, "left", (), (WindowInfo("Demo", "Demo 窗口", 400, 300), builder.geo))
        for ch in "hi":
            builder.on_char(ch, chat)
        builder.on_click(400, 250, "left", (), chat)
        stop.wait()

    client.app.state.studio.app.listen = listen
    d = new_workflow(client)
    client.post("/api/record/start", json={"workflow_id": d["id"], "record_delays": False})
    return client.post("/api/record/stop").json()


def _record_with(client, listen):
    """用这段假操作录一遍，等操作做完再停（盯悬停的线程在停止录制时就退出了）。"""
    done = threading.Event()

    def run(builder, stop):
        listen(builder)
        done.set()
        stop.wait()

    client.app.state.studio.app.listen = run
    d = new_workflow(client)
    client.post("/api/record/start", json={"workflow_id": d["id"], "record_delays": False})
    assert done.wait(15)
    return client.post("/api/record/stop").json()


def _clear_pages(client, sid):
    """把输入 / 发送步骤上的页面去掉，回到「还没设在哪个画面执行」。"""
    workflow = client.get(f"/api/workflows/{sid}/detail").json()["workflow"]
    for s in workflow["steps"]:
        s.pop("expected_page", None)
    return client.put(f"/api/workflows/{sid}/detail", json=workflow).json()


def _workflow_with_targets(client):
    """一个草稿工作流：一次点击、一次悬停，都按图找（目标是画面上 (50, 40) 那块纹理）。"""
    d = new_workflow(client)
    sid = d["id"]
    workflow = d["workflow"]
    workflow["steps"] = [{"id": "s01", "action": "click", "x": 70, "y": 55},
                       {"id": "s02", "action": "hover", "x": 70, "y": 55, "seconds": 1}]
    client.put(f"/api/workflows/{sid}/detail", json=workflow)
    client.post(f"/api/workflows/{sid}/capture")
    for step in ("s01", "s02"):
        r = client.post(f"/api/workflows/{sid}/targets", json={"step_id": step, "x": 50, "y": 40, "w": 40, "h": 30})
        assert r.status_code == 200, r.text
    return sid
