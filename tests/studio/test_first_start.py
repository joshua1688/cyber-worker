"""启动时要不要先读那段长提示：没说过话的新用户不读，第一句不用排在它后面等。"""
from __future__ import annotations

import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fakes import FakeHotkeys, FakeIO
from fastapi.testclient import TestClient

from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io.hotkeys import HotkeyManager
from cyber_worker.automation.runner import Runner
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.bootstrap import App
from cyber_worker.config import Config, PathsConfig
from cyber_worker.infra.llm.build import from_config
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.studio.server import create_app

WAIT = 5.0


@pytest.fixture
def model():
    asked: list[int] = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _say(self, body: dict):
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self._say({"data": [{"id": "m"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.endswith("/chat/completions") and body.get("tools"):
                asked.append(1)
            self._say({"choices": [{"message": {"content": "好"}}]})

    srv = HTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1", asked
    srv.shutdown()


class _Idle:
    def idle_seconds(self):
        return 999.0

    def start(self):
        pass

    def stop(self):
        pass


@pytest.fixture
def start(tmp_path, monkeypatch, model):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    url, asked = model
    data, cfg = tmp_path / "user_data", tmp_path / "config.toml"
    cfg.write_text(f'[llm]\nprovider = "llamacpp"\nbase_url = "{url}"\nmodel = "m"\n', encoding="utf-8")
    config = Config.load(cfg).model_copy(update={"paths": PathsConfig(user_data=data)})
    io, audit, storage = FakeIO(), SqliteAuditStore(connect(data / "state.db")), ScreenshotStorage(data / "screenshots")
    executor = Executor(_Idle(), poll_interval=0.01)

    def go():
        app = App(config=config, io=io, activity=executor.activity, storage=storage, audit=audit,
                  runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None),
                  executor=executor, listen=lambda b, s: s.wait(), wait_click=lambda t: None,
                  hotkeys=HotkeyManager(FakeHotkeys()), config_path=cfg, llm=from_config(config.llm, tmp_path / ".env"))
        return create_app(app, run_idle_sec=0)
    yield go, data, asked
    executor.shutdown()


def _read(asked: list[int], seconds: float) -> bool:
    until = time.monotonic() + seconds
    while not asked and time.monotonic() < until:
        time.sleep(0.02)
    return bool(asked)


def test_a_newcomer_waits_for_nothing_and_a_regular_is_warmed(start):
    go, data, asked = start
    with TestClient(go(), base_url="http://127.0.0.1:9999") as c:
        live = c.app.state.studio.live
        assert live.unread and not _read(asked, 0.5)
        live._after_run(False)  # 回完第一句：这时才读
        assert _read(asked, WAIT) and not live.unread
    asked.clear()
    (data / "runs").mkdir(parents=True, exist_ok=True)
    (data / "runs" / "2027-01-01.jsonl").write_text("{}\n", encoding="utf-8")
    with TestClient(go(), base_url="http://127.0.0.1:9999") as c:
        assert not c.app.state.studio.live.unread and _read(asked, WAIT)
