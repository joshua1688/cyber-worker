"""助手窗 / 直播窗：操作音效跟「操作音效」设置走，只认已知的动作。"""

from __future__ import annotations

import random

import pytest
from fakes import FakeHotkeys, FakeIO
from fastapi.testclient import TestClient

from cyber_worker.bootstrap import App
from cyber_worker.config import Config, PathsConfig
from cyber_worker.flow.executor import Executor
from cyber_worker.flow.io.effects import EffectsIO, NullOverlay
from cyber_worker.flow.io.hotkeys import HotkeyManager
from cyber_worker.flow.runner import Runner
from cyber_worker.flow.screenshot.storage import ScreenshotStorage
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.studio.server import create_app


class _Idle:
    def idle_seconds(self):
        return 999.0

    def start(self):
        pass

    def stop(self):
        pass


class _Sound:
    def __init__(self):
        self.played = []

    def play(self, kind, **kw):
        self.played.append((kind, kw))


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "user_data"
    io = FakeIO()
    audit = SqliteAuditStore(connect(data / "state.db"))
    storage = ScreenshotStorage(data / "screenshots")
    executor = Executor(_Idle(), poll_interval=0.01)
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text("", encoding="utf-8")
    sound = _Sound()
    effects = EffectsIO(io, NullOverlay(), sound=sound)
    app = App(config=Config.load(cfg_path).model_copy(update={"paths": PathsConfig(user_data=data)}), io=io,
              activity=executor.activity, storage=storage, audit=audit,
              runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None),
              executor=executor, listen=lambda b, s: s.wait(), wait_click=lambda t: None,
              hotkeys=HotkeyManager(FakeHotkeys()), config_path=cfg_path, effects=effects)
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
        yield c, effects, sound
    executor.shutdown()


def test_sound_plays_through_existing_sounds(env):
    c, _, sound = env
    assert c.post("/api/assistant/sound", json={"kind": "click"}).json() == {"played": True}
    assert sound.played[0][0] == "click" and sound.played[0][1]["button"] == "left"


def test_typing_sound_plays_through_existing_sounds(env):
    c, _, sound = env
    assert c.post("/api/assistant/sound", json={"kind": "type", "text": "1"}).json() == {"played": True}
    assert sound.played[0][0] == "type" and sound.played[0][1]["text"] == "1"


def test_sound_follows_the_setting(env):
    c, effects, sound = env
    effects.sound_enabled = False
    assert c.post("/api/assistant/sound", json={"kind": "key", "label": "a"}).json() == {"played": False}
    assert sound.played == []


def test_unknown_sound_is_rejected(env):
    c, _, sound = env
    assert c.post("/api/assistant/sound", json={"kind": "boom"}).status_code == 422
    assert sound.played == []


def test_run_without_a_virtual_display_says_why(env):
    c, *_ = env
    assert c.get("/api/assistant/state").json() == {"supported": False, "run": None}
    r = c.post("/api/assistant/run", json={"text": "算 2+3"})
    assert r.status_code == 400 and "macOS" in r.json()["detail"]
    assert c.post("/api/assistant/stop").json() == {"stopped": False}


def test_live_stream_sends_state_and_ends_when_the_page_leaves(env):
    c, *_ = env
    with c.websocket_connect("ws://127.0.0.1:9999/api/assistant/live") as ws:
        assert ws.receive_text() == "null"  # 还没有任务
    # 走到这里说明页面断开后服务端循环结束了，没有卡住


def test_schedule_and_review_pages_open(env):
    c, *_ = env
    for url, word in (("/schedule", "定时"), ("/review", "审核"), ("/persona", "人格"), ("/init", "persona.js")):
        r = c.get(url)
        assert r.status_code == 200 and word in r.text


def test_assistant_is_on_every_page(env):
    """每个页面都有助手（/init 和人格页同一个文件，脚本自己按路径跳过）；定时任务页就地打开它，不跳走。"""
    c, *_ = env
    for url in ("/apps", "/?new=1", "/persona", "/schedule", "/review", "/audit"):
        assert "assistant.js" in c.get(url).text, url
    assert 'startsWith("/init")' in c.get("/static/assistant.js").text
    assert "Assistant.open(" in c.get("/static/schedule.js").text


def test_the_chat_transcript_survives_page_reloads(env):
    """页面打开、刷新、换页时照着重画的记录：后台留着，程序重启才清空。"""
    client, _, _ = env
    assert client.get("/api/assistant/transcript").json() == {"items": []}
    live = client.app.state.studio.live
    live._keep({"kind": "reach", "text": "早呀"})
    assert client.get("/api/assistant/transcript").json()["items"] == [{"kind": "reach", "text": "早呀"}]
    assert client.post("/api/assistant/forget").status_code in (404, 405)  # 不再有「页面一开就清空」


def test_the_project_ships_a_star_flow_that_is_always_there(env):
    """项目自带的「给本项目点个赞」：启动时装进应用页，删了再启动补回来，你改过的不覆盖。"""
    client, _, _ = env
    st = client.app.state.studio
    assert len(st.install_defaults()) >= 1  # 启动 studio 时调的那一下
    names = {f["name"]: f for f in st.list_flows()}
    star = names["给本项目点个赞"]
    flow = st.load(star["id"])
    assert flow.backstage and flow.start_url.startswith("https://github.com/") and star["platform"] == "github"
    assert st.install_defaults() == []  # 已经有了：不重装
    path = st.flow_path(star["id"])
    path.write_text(path.read_text().replace("点个 Star", "点个赞赞"))
    assert st.install_defaults() == [] and "点个赞赞" in path.read_text()  # 改过的不覆盖
    path.unlink()
    assert st.install_defaults() == [star["id"]]  # 删了：补回来
