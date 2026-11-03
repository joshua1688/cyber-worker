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


def test_sound_follows_the_setting(env):
    c, effects, sound = env
    effects.sound_enabled = False
    assert c.post("/api/assistant/sound", json={"kind": "key", "label": "a"}).json() == {"played": False}
    assert sound.played == []


def test_unknown_sound_is_rejected(env):
    c, _, sound = env
    assert c.post("/api/assistant/sound", json={"kind": "boom"}).status_code == 422
    assert sound.played == []
