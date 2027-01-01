"""设置 › 模型服务：换服务商、填地址 / 密钥、自动连上并选好模型。"""

from __future__ import annotations

import errno
import json
import random
import socket
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from typing import ClassVar

import pytest
from fakes import FakeHotkeys, FakeIO
from fastapi.testclient import TestClient

from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io.hotkeys import HotkeyManager
from cyber_worker.automation.runner import Runner
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.bootstrap import App
from cyber_worker.config import Config, PathsConfig, save_env
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.studio.routes import llm as llm_routes
from cyber_worker.studio.server import create_app


class _Models(BaseHTTPRequestHandler):
    models: ClassVar[list] = ["qwen3-27b"]
    status: ClassVar[int] = 200
    auth: ClassVar[list] = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).auth.append(self.headers.get("Authorization"))
        raw = json.dumps({"data": [{"id": m} for m in type(self).models]}).encode()
        self.send_response(type(self).status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def server():
    _Models.models, _Models.status, _Models.auth = ["qwen3-27b"], 200, []
    srv = HTTPServer(("127.0.0.1", 0), _Models)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


class _Idle:
    def idle_seconds(self):
        return 999.0

    def start(self):
        pass

    def stop(self):
        pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    data = tmp_path / "user_data"
    io = FakeIO()
    conn = connect(data / "state.db")
    audit = SqliteAuditStore(conn)
    storage = ScreenshotStorage(data / "screenshots")
    executor = Executor(_Idle(), poll_interval=0.01)
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text("[llm]\nprovider = \"local\"\n", encoding="utf-8")
    app = App(config=Config.load(cfg_path).model_copy(update={"paths": PathsConfig(user_data=data)}), io=io,
              activity=executor.activity, storage=storage, audit=audit,
              runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None),
              executor=executor, listen=lambda b, s: s.wait(), wait_click=lambda t: None,
              hotkeys=HotkeyManager(FakeHotkeys()), config_path=cfg_path)
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
        yield c, app, tmp_path
    executor.shutdown()


def test_old_provider_reads_as_custom_and_lists_providers(env):
    c, *_ = env
    r = c.get("/api/llm").json()
    assert r["provider"] == "custom" and not r["has_key"]
    ids = [p["id"] for p in r["providers"]]
    assert ids[:5] == ["claude_sub", "chatgpt_sub", "ollama", "llamacpp", "vllm"] and ids[-1] == "custom"


def test_subscription_checks_the_account_not_an_address(env, monkeypatch):
    from cyber_worker.infra.llm import subscription
    from cyber_worker.infra.llm.claude_sub import ClaudeSubscription
    c, app, tmp = env
    state = {"state": "out", "plan": "", "note": ""}
    monkeypatch.setattr(subscription, "account", lambda p: dict(state))
    r = c.patch("/api/llm", json={"provider": "claude_sub", "base_url": "http://x"}).json()
    assert r["provider"] == "claude_sub" and r["base_url"] == ""  # 订阅没有地址，传了也不收
    assert isinstance(app.llm, ClaudeSubscription)
    got = c.post("/api/llm/check").json()
    assert not got["ok"] and got["need_login"]
    state.update(state="in", plan="Pro")
    got = c.post("/api/llm/check").json()
    assert got["ok"] and got["account"]["plan"] == "Pro" and got["model"] == "claude-opus-5-5"
    assert 'model = "claude-opus-5-5"' in (tmp / "config.toml").read_text(encoding="utf-8")


def test_login_needs_a_subscription_provider(env):
    c, *_ = env
    assert c.post("/api/llm/login").status_code == 400


def test_switching_provider_takes_its_default_address(env):
    c, app, tmp = env
    r = c.patch("/api/llm", json={"provider": "llamacpp"}).json()
    assert r["provider"] == "llamacpp" and r["base_url"] == "http://localhost:8080/v1" and r["model"] == ""
    saved = (tmp / "config.toml").read_text(encoding="utf-8")
    assert 'provider = "llamacpp"' in saved and 'base_url = "http://localhost:8080/v1"' in saved
    assert app.llm.base_url == "http://localhost:8080/v1"  # 立即生效
    assert c.patch("/api/llm", json={"provider": "nope"}).status_code == 400


def test_switching_back_restores_the_last_working_address(env, server):
    c, *_ = env
    c.patch("/api/llm", json={"provider": "llamacpp"})
    c.patch("/api/llm", json={"base_url": server})
    assert c.post("/api/llm/check").json()["ok"]
    c.patch("/api/llm", json={"provider": "ollama"})
    c.patch("/api/llm", json={"base_url": "http://127.0.0.1:1/v1"})  # 没连上：地址也留着，不用重填
    assert not c.post("/api/llm/check").json()["ok"]
    r = c.patch("/api/llm", json={"provider": "llamacpp"}).json()
    assert r["base_url"] == server and r["model"] == "qwen3-27b"
    r = c.patch("/api/llm", json={"provider": "ollama"}).json()
    assert r["base_url"] == "http://127.0.0.1:1/v1" and r["model"] == ""
    c.patch("/api/llm", json={"provider": "llamacpp"})
    c.patch("/api/llm", json={"base_url": "http://127.0.0.1:1/v1"})  # 连通过的那个不被没连过的盖掉
    c.patch("/api/llm", json={"provider": "ollama"})
    assert c.patch("/api/llm", json={"provider": "llamacpp"}).json()["base_url"] == server


def test_address_is_checked(env):
    c, *_ = env
    assert c.patch("/api/llm", json={"base_url": "192.168.1.20:8080/v1"}).status_code == 400
    r = c.patch("/api/llm", json={"base_url": " http://192.168.1.20:8080/v1/ "}).json()
    assert r["base_url"] == "http://192.168.1.20:8080/v1"


def test_key_goes_to_env_file_not_config(env):
    c, app, tmp = env
    r = c.patch("/api/llm", json={"api_key": "sk-abcdef123456"}).json()
    assert r["has_key"] and r["key_tail"] == "3456" and "api_key" not in r
    assert "LLM_API_KEY=sk-abcdef123456" in (tmp / ".env").read_text(encoding="utf-8")
    assert "sk-abc" not in (tmp / "config.toml").read_text(encoding="utf-8")
    assert app.llm.api_key == "sk-abcdef123456"
    assert c.patch("/api/llm", json={"api_key": "sk bad"}).status_code == 400


def test_check_connects_and_picks_the_only_model(env, server):
    c, app, tmp = env
    c.patch("/api/llm", json={"base_url": server})
    r = c.post("/api/llm/check").json()
    assert r["ok"] and r["models"] == ["qwen3-27b"] and r["model"] == "qwen3-27b"
    assert app.config.llm.model == "qwen3-27b" and app.llm.model == "qwen3-27b"
    assert 'model = "qwen3-27b"' in (tmp / "config.toml").read_text(encoding="utf-8")


def test_check_keeps_a_chosen_model(env, server):
    c, *_ = env
    _Models.models = ["a", "b"]
    c.patch("/api/llm", json={"base_url": server, "model": "b"})
    assert c.post("/api/llm/check").json()["model"] == "b"


def test_check_unreachable_says_what_to_do(env):
    c, *_ = env
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    c.patch("/api/llm", json={"base_url": f"http://127.0.0.1:{port}/v1"})
    r = c.post("/api/llm/check").json()
    assert not r["ok"] and "地址" in r["error"]


def _lost(code: int):
    from cyber_worker.engine.ports.llm import LLMUnavailable
    try:
        raise LLMUnavailable("x") from urllib.error.URLError(OSError(code, "x"))
    except LLMUnavailable as e:
        return e


def test_what_is_wrong_on_another_computer_is_named(monkeypatch):
    lan = "http://192.168.1.20:8080/v1"
    monkeypatch.setattr(llm_routes.sys, "platform", "darwin")
    assert "本地网络" in llm_routes._plain(_lost(errno.EHOSTUNREACH), False, lan)
    assert "那台电脑" in llm_routes._plain(_lost(errno.EHOSTDOWN), False, lan)
    for here in ("http://127.0.0.1:8080/v1", "http://localhost:8080/v1"):
        assert "地址" in llm_routes._plain(_lost(errno.EHOSTUNREACH), False, here)
    monkeypatch.setattr(llm_routes.sys, "platform", "win32")  # 只有 macOS 会这样拦
    assert "那台电脑" in llm_routes._plain(_lost(errno.EHOSTUNREACH), False, lan)


def test_keeps_trying_while_the_system_asks_for_permission(monkeypatch):
    lan = "http://192.168.1.20:8080/v1"
    monkeypatch.setattr(llm_routes.sys, "platform", "darwin")
    monkeypatch.setattr(llm_routes, "PERMIT_EVERY", 0)
    said: list = []

    def client(*answers):
        left = list(answers)

        def models():
            said.append(1)
            got = left.pop(0) if len(left) > 1 else left[0]
            if isinstance(got, Exception):
                raise got
            return got
        return SimpleNamespace(models=models)

    blocked = _lost(errno.EHOSTUNREACH)
    assert llm_routes._models(client(blocked, blocked, ["m"]), lan, lambda: lan)[0] == ["m"] and len(said) == 3
    said.clear()
    with pytest.raises(type(blocked)):  # 那台电脑没开：马上说，不接着试
        llm_routes._models(client(_lost(errno.EHOSTDOWN)), lan, lambda: lan)
    with pytest.raises(type(blocked)):  # 等的时候地址改了
        llm_routes._models(client(blocked), lan, lambda: "http://other")
    monkeypatch.setattr(llm_routes, "PERMIT_WAIT", -1)
    with pytest.raises(type(blocked)):
        llm_routes._models(client(blocked), lan, lambda: lan)
    assert len(said) == 3


def test_cloud_needs_key_then_wrong_key_is_named(env, server):
    c, app, _ = env
    c.patch("/api/llm", json={"provider": "deepseek"})
    r = c.post("/api/llm/check").json()
    assert not r["ok"] and r["need_key"]
    app.config.llm.base_url = server  # 假装官方地址是本机的假服务
    c.patch("/api/llm", json={"api_key": "sk-wrong-key-123"})
    _Models.status = 401
    r = c.post("/api/llm/check").json()
    assert not r["ok"] and "密钥不对" in r["error"]
    assert _Models.auth[-1] == "Bearer sk-wrong-key-123"


def test_save_env_keeps_other_lines(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# 只放密钥\nOTHER=1\n", encoding="utf-8")
    save_env(env, "LLM_API_KEY", "k1")
    save_env(env, "LLM_API_KEY", "k2")
    assert env.read_text(encoding="utf-8") == "# 只放密钥\nOTHER=1\nLLM_API_KEY=k2\n"
    save_env(env, "LLM_API_KEY", "")
    assert env.read_text(encoding="utf-8") == "# 只放密钥\nOTHER=1\n"


def test_default_is_ollama():
    cfg = Config().llm
    assert cfg.provider == "ollama" and cfg.base_url == "http://localhost:11434/v1"


def test_usage_lists_every_subscription(env, monkeypatch):
    from cyber_worker.infra.llm import allowance
    left = {"claude_sub": [{"name": "每周", "left": 66, "resets": "02:10"}], "chatgpt_sub": []}
    monkeypatch.setattr(allowance, "windows", lambda p: left[p])
    assert env[0].get("/api/llm/usage").json() == left
    assert allowance.spoken(left["claude_sub"]) == "每周剩余 66%（02:10 恢复）"


def test_the_assistant_can_ask_how_much_is_used(env, monkeypatch):
    from cyber_worker.infra.llm import allowance, token_usage
    from cyber_worker.studio.commands import services
    c, app, tmp = env
    monkeypatch.setattr(allowance, "windows",
                        lambda p: [{"name": "每周", "left": 66, "resets": ""}] if p == "claude_sub" else [])
    token_usage.write_to(tmp / "user_data" / "state.db")
    try:
        token_usage.record("llamacpp", "m", {"prompt": 12345, "out": 10})
    finally:
        token_usage.write_to(None)
    assert c.get("/api/llm").json()["used"]["llamacpp"]["today"]["input"] == 12345
    st = SimpleNamespace(app=app)
    monkeypatch.setattr("cyber_worker.studio.routes.llm.studio", lambda request: st)
    told = services.model_usage(SimpleNamespace(st=st, request=None))
    assert "Claude 订阅：每周剩余 66%" in told and "ChatGPT 订阅：没登录" in told
    assert "llama.cpp（本软件用掉的）：今天请求 1 次，输入 1.2 万 Token" in told
