"""直播推流设置 / 开播校验，推送渠道的添加、管理、删除，以及分发器的路由。"""

from __future__ import annotations

import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from typing import ClassVar

import pytest
from fakes import FakeHotkeys, FakeIO
from fastapi.testclient import TestClient

from cyber_worker.automation.broadcast.stream import push_url
from cyber_worker.automation.broadcast.stream_worker import canvas_size
from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io.hotkeys import HotkeyManager
from cyber_worker.automation.runner import Runner
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.bootstrap import App
from cyber_worker.config import Config, PathsConfig
from cyber_worker.engine.notify import Bot, Notifier
from cyber_worker.engine.ports.notify import Inbound, Notice
from cyber_worker.infra.notify.webhook import CustomWebhook
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.studio.server import create_app


class _Sink(BaseHTTPRequestHandler):
    got: ClassVar[list] = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        type(self).got.append(json.loads(self.rfile.read(size)))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def sink():
    _Sink.got = []
    srv = HTTPServer(("127.0.0.1", 0), _Sink)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/hook"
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
    monkeypatch.delenv("STREAM_KEY", raising=False)
    data = tmp_path / "user_data"
    io = FakeIO()
    conn = connect(data / "state.db")
    audit = SqliteAuditStore(conn)
    executor = Executor(_Idle(), poll_interval=0.01)
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text("", encoding="utf-8")
    app = App(config=Config.load(cfg_path).model_copy(update={"paths": PathsConfig(user_data=data)}), io=io,
              activity=executor.activity, storage=ScreenshotStorage(data / "screenshots"), audit=audit,
              runner=Runner(io, ScreenshotStorage(data / "screenshots"), audit, rng=random.Random(0), sleep=lambda s: None),
              executor=executor, listen=lambda b, s: s.wait(), wait_click=lambda t: None,
              hotkeys=HotkeyManager(FakeHotkeys()), config_path=cfg_path)
    with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
        yield c, app, tmp_path
    executor.shutdown()


def test_push_url_and_canvas():
    assert push_url("rtmp://live-push.bilivideo.com/live-bvc/", "?streamname=x&key=y") == \
        "rtmp://live-push.bilivideo.com/live-bvc/?streamname=x&key=y"
    assert push_url("rtmp://host/app", "abc") == "rtmp://host/app/abc"
    assert canvas_size(None, 720) == (1280, 720)
    assert canvas_size(1200, None) == (2132, 1200)


def test_stream_settings_keep_key_out_of_page(env):
    c, _, tmp = env
    r = c.get("/api/stream").json()
    assert r["platform"] == "bilibili" and r["quality"] == "hd" and not r["has_key"] and r["status"]["state"] == "off"
    assert c.post("/api/stream/start").status_code == 400  # 没填推流码不开播
    r = c.patch("/api/stream", json={"key": "?streamname=abc&key=secret1234", "quality": "smooth"}).json()
    assert r["has_key"] and r["key_tail"] == "1234" and "secret" not in json.dumps(r)
    assert "STREAM_KEY=" in (tmp / ".env").read_text() and 'quality = "smooth"' in (tmp / "config.toml").read_text()
    assert r["url"].startswith("rtmp://live-push.bilivideo.com")  # B 站的推流地址预先填好
    assert all(p["key_link"] for p in r["platforms"] if p["id"] != "custom")  # 每个平台都有获取链接
    assert [q["label"] for q in r["qualities"]] == ["流畅", "高清", "原画"]
    r = c.patch("/api/stream", json={"platform": "douyin", "url": "rtmp://push.example/live"}).json()
    assert r["url"] == "rtmp://push.example/live"
    r = c.patch("/api/stream", json={"platform": "custom"}).json()
    assert r["url"] == ""  # 换平台不带走上一个平台的地址
    assert c.post("/api/stream/start").status_code == 400  # 自定义平台没填推流地址
    assert c.patch("/api/stream", json={"url": "http://x"}).status_code == 400


def test_add_manage_delete_webhook_bot(env, sink):
    c, _, tmp = env
    r = c.post("/api/notify", json={"platform": "webhook", "values": {"url": sink}})
    assert r.status_code == 200, r.text
    bot = r.json()
    assert bot["state"] == "connected" and not bot["two_way"] and _Sink.got[-1]["event"] == "test"
    assert sink not in (tmp / "config.toml").read_text() and "NOTIFY_N1_URL" in (tmp / ".env").read_text()
    r = c.patch(f"/api/notify/{bot['id']}", json={"events": ["done"]}).json()
    assert r["events"] == ["done"]
    assert c.post(f"/api/notify/{bot['id']}/test").status_code == 200
    r = c.post("/api/commands/run", json={"id": "push.delete", "args": {"bot": bot["id"]}}).json()
    assert r["data"]["bots"] == [] and "notify.n1" not in (tmp / "config.toml").read_text()
    c.post("/api/commands/run", json={"id": "action.undo", "args": {"id": r["undo"]}})  # 删错了：撤销
    back = c.get("/api/notify").json()["bots"]
    assert [b["id"] for b in back] == [bot["id"]] and back[0]["events"] == ["done"]
    assert "NOTIFY_N1_URL" in (tmp / ".env").read_text()
    r = c.delete(f"/api/notify/{bot['id']}").json()
    assert r["bots"] == [] and "notify.n1" not in (tmp / "config.toml").read_text()
    assert c.post("/api/notify", json={"platform": "webhook", "values": {"url": ""}}).status_code == 400


class _Chan:
    two_way = True

    def __init__(self):
        self.sent, self.replies = [], []

    def send(self, notice):
        self.sent.append(notice)

    def reply(self, target, notice):
        self.replies.append((target, notice.whole))

    def start(self, on_message):
        pass

    def stop(self):
        pass

    state = ("connected", "")


def _wait(cond):
    deadline = time.monotonic() + 2
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.01)
    return cond()


def test_notifier_routes_inbound_and_replies_to_origin():
    said, decided = [], []
    n = Notifier(say=lambda t: (said.append(t) or "r1", False),
                 approve=lambda i: decided.append(("ok", i)), reject=lambda i: decided.append(("no", i)))
    ch = _Chan()
    n.put(Bot("b", "飞书", ch, {"done", "review"}))
    n.heard("b", Inbound("帮我查天气", "chat1"))
    assert said == ["帮我查天气"]
    n.event("working", {"run_id": "r1", "title": "查天气"})  # 真要动手：才回「开始做」
    assert _wait(lambda: ("chat1", "开始做：查天气") in ch.replies)
    n.event("end", {"run_id": "r1", "task": True, "status": "done", "title": "查天气", "text": "晴"})
    assert _wait(lambda: ("chat1", "晴") in ch.replies)
    assert not ch.sent  # 派活的会话已经回了结果，不再重复推一条「做完了」
    n.heard("b", Inbound("发 3", "chat1"))
    assert decided == [("ok", 3)]
    n.review_added(4, "家庭群", "好的")
    assert _wait(lambda: ch.sent and ch.sent[-1].kind == "review")
    n.publish(Notice("live", "开播了"))
    time.sleep(0.05)
    assert ch.sent[-1].kind == "review"  # 没订阅开播


def test_webhook_rejects_bad_url():
    from cyber_worker.engine.ports.notify import NotifyError
    with pytest.raises(NotifyError):
        CustomWebhook("ftp://x")


def test_view_report_reaches_the_scene_page(env):
    c, _, _ = env
    st = c.app.state.studio
    assert c.post("/api/assistant/view", json={"storage": {"cw.persona": "x", "other": "y"}}).json()["ok"]
    assert c.post("/api/assistant/view", json={"full": True, "chat": True, "draft": "帮我"}).json()["ok"]
    assert c.get("/api/assistant/view").json() == {"full": True, "chat": True, "draft": "帮我", "worker": None, "said": None}
    assert c.post("/api/assistant/view", json={"worker": "w2", "said": {"n": 1, "text": "加油"}}).json()["ok"]
    said = {"n": 1, "text": "加油"}
    assert c.get("/api/assistant/view").json() == {"full": True, "chat": True, "draft": "帮我", "worker": "w2", "said": said}
    assert st.scene_view["storage"] == {"cw.persona": "x"}
    assert c.get("/scene").status_code == 200


def test_your_keys_reach_the_worker_and_unreported_last_chars_sound_before_enter(env):
    c, _, _ = env
    st = c.app.state.studio
    calls = []
    st.live.you_typed = lambda worker, before, after, sent=False: calls.append((worker, before, after, sent))
    c.post("/api/assistant/view", json={"worker": "w1", "draft": "第三轮"})
    c.post("/api/assistant/view", json={"draft": "第三轮之后就"})
    # 选完字马上回车：「停下」从没单独报过，发出去时先补上它的声音，再一声回车
    c.post("/api/assistant/view", json={"draft": "", "said": {"n": 1, "text": "第三轮之后就停下"}})
    assert calls == [("w1", "", "第三轮", False), ("w1", "第三轮", "第三轮之后就", False),
                     ("w1", "第三轮之后就", "第三轮之后就停下", False), ("w1", "", "", True)]
    # 发出去时输入框里还是整句，下一次才报清空：那是发送清空的，不是一个个删的，不响一串退格
    calls.clear()
    c.post("/api/assistant/view", json={"draft": "再快点"})
    c.post("/api/assistant/view", json={"said": {"n": 2, "text": "再快点"}})
    c.post("/api/assistant/view", json={"draft": ""})
    assert calls == [("w1", "", "再快点", False), ("w1", "", "", True)]


def test_storage_says_how_full_the_disk_is(env):
    from unittest import mock
    client, _app, _tmp = env
    with mock.patch("cyber_worker.automation.media.disk.usage", return_value=(4 << 30, 500 << 30)):
        got = client.get("/api/videos/storage").json()
    assert got == {"free": 4 << 30, "total": 500 << 30, "level": "full"}


def test_videos_lists_finished_downloads_with_shots_and_deletes_them(env):
    from unittest import mock
    client, _app, tmp_path = env
    root = tmp_path / "user_data" / "videos"
    (root / "徒步").mkdir(parents=True)
    (root / "徒步" / "徒步.mp4").write_bytes(b"x" * 2048)
    (root / "徒步" / "info.json").write_text(json.dumps({"title": "徒步", "url": "https://example.com/a.mp4", "seconds": 12.0,
                                                       "height": 1080, "width": 1920, "at": "2026-11-16T15:20:00"}))
    (root / "徒步" / "brief.json").write_text(json.dumps({"shots": [{}, {}, {"repeat": True}]}))
    (root / "半截").mkdir()
    (root / "半截" / "半截.mp4.part").write_bytes(b"x")  # 还在下（没有 info.json）：不列
    got = client.get("/api/videos").json()
    assert [(i["id"], i["shots"], i["height"], i["bytes"]) for i in got["items"]] == [("徒步/徒步.mp4", 2, 1080, 2048)]
    assert client.get("/api/videos/file/徒步/徒步.mp4").status_code == 200
    with mock.patch("cyber_worker.automation.media.library.trash", side_effect=lambda p: __import__("shutil").rmtree(p)) as bin_:
        assert client.delete("/api/videos/徒步/徒步.mp4").status_code == 200
    assert bin_.call_args.args[0].name == "徒步" and not (root / "徒步").exists()   # 整个文件夹一起（挪进废纸篓）
    assert client.get("/api/videos/file/徒步/徒步.mp4").status_code == 404


def test_videos_download_needs_web_links(env):
    client, *_ = env
    assert client.post("/api/videos/download", json={"urls": ["/Users/me/a.mp4"]}).status_code == 400
    assert client.post("/api/videos/download", json={"urls": ["  "]}).status_code == 400


def test_recordings_report_resolution_and_export_into_user_data(env):
    from cyber_worker.studio.routes.recordings import exports_of
    client, _app, tmp_path = env
    day = tmp_path / "user_data" / "recordings" / "2026-11-16"
    day.mkdir(parents=True)
    (day / "贪吃蛇-第1局-090000.mp4").write_bytes(b"x")
    (day / "贪吃蛇-第1局-090000.json").write_text(json.dumps({"game": "贪吃蛇", "round": 1, "height": 1080}))
    assert client.get("/api/recordings").json()["items"][0]["height"] == 1080
    request = SimpleNamespace(app=client.app)  # 导出不再放系统「下载」文件夹，放项目的 user_data/exports
    assert exports_of(request) == tmp_path / "user_data" / "exports" and exports_of(request).is_dir()


def test_parse_services_route(env):
    c, _, _ = env
    assert c.get("/api/parse").json() == {"services": []}
    r = c.put("/api/parse", json={"urls": ["https://parse.example.com/api?url=", "", "https://parse.example.com/api?url="]})
    assert r.json() == {"services": [{"url": "https://parse.example.com/api?url="}]}
    assert c.put("/api/parse", json={"urls": ["parse.example.com"]}).status_code == 400
    assert c.get("/api/parse").json()["services"][0]["url"] == "https://parse.example.com/api?url="
    assert c.post("/api/parse/check", json={"url": "http://127.0.0.1:9/x"}).json()["ok"] is False


def test_video_analysis_images_are_served_only_from_the_videos_folder(env):
    client, _app, tmp_path = env
    shot = tmp_path / "user_data" / "videos" / "徒步-分镜" / "分镜" / "镜头01.jpg"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"\xff\xd8jpg")
    (tmp_path / "secret.jpg").write_bytes(b"no")
    assert client.get("/api/videos/brief/徒步-分镜/分镜/镜头01.jpg").content == b"\xff\xd8jpg"
    assert client.get("/api/videos/brief/../../secret.jpg").status_code == 404
    assert client.get("/api/videos/brief/%2E%2E/%2E%2E/secret.jpg").status_code == 404
    assert client.get("/api/videos/brief/徒步-分镜/brief.json").status_code == 404
    assert client.post("/api/videos/reveal", json={"folder": "../.."}).status_code == 404


def test_renaming_a_video_moves_its_folder_file_and_analysis_paths(env):
    client, _app, tmp_path = env
    root = tmp_path / "user_data" / "videos"
    (root / "index" / "shots").mkdir(parents=True)
    (root / "index" / "index.mp4").write_bytes(b"x" * 2048)
    (root / "index" / "info.json").write_text(json.dumps({"title": "index", "url": "https://example.com/v/index.m3u8"}))
    (root / "index" / "brief.json").write_text(json.dumps(
        {"video": str(root / "index" / "index.mp4"), "shots": [{"image": str(root / "index" / "shots" / "shot01.jpg")}]}))
    (root / "周末徒步").mkdir()
    (root / "周末徒步" / "周末徒步.mp4").write_bytes(b"x")
    (root / "周末徒步" / "info.json").write_text("{}")
    r = client.patch("/api/videos/index/index.mp4", json={"title": "周末徒步"})   # 同名的已经有了：加 -2
    assert r.json() == {"id": "周末徒步-2/周末徒步-2.mp4", "title": "周末徒步"}
    assert not (root / "index").exists() and (root / "周末徒步-2" / "周末徒步-2.mp4").exists()
    assert json.loads((root / "周末徒步-2" / "info.json").read_text())["title"] == "周末徒步"
    brief = json.loads((root / "周末徒步-2" / "brief.json").read_text())
    assert brief["video"] == str(root / "周末徒步-2" / "周末徒步-2.mp4")
    assert brief["shots"][0]["image"] == str(root / "周末徒步-2" / "shots" / "shot01.jpg")
    assert client.patch("/api/videos/周末徒步-2/周末徒步-2.mp4", json={"title": "  "}).status_code == 400


def test_image_viewer_menu_actions(env, monkeypatch):
    """图片查看器 ⋯：设为封面（盖过自动挑的分镜图、列表顺序不变）、存到下载文件夹（重名加 -2）、选中文件 / 默认程序打开。"""
    from PIL import Image

    from cyber_worker.studio.routes import videos as routes
    client, _app, tmp_path = env
    root = tmp_path / "user_data" / "videos"
    (root / "徒步" / "shots").mkdir(parents=True)
    (root / "徒步" / "徒步.mp4").write_bytes(b"x")
    (root / "徒步" / "info.json").write_text(json.dumps({"title": "徒步"}))
    Image.new("RGB", (32, 18), (200, 60, 60)).save(root / "徒步" / "shots" / "shot02.jpg")
    before = (root / "徒步" / "info.json").stat().st_mtime_ns
    assert client.post("/api/videos/cover", json={"file": "徒步/shots/shot02.jpg"}).status_code == 200
    assert json.loads((root / "徒步" / "info.json").read_text())["cover_picked"] is True
    assert (root / "徒步" / "info.json").stat().st_mtime_ns == before
    assert client.get("/api/videos").json()["items"][0]["cover_at"] > 0
    assert client.get("/api/videos/thumb/徒步/徒步.mp4").content == (root / "徒步" / "cover.jpg").read_bytes()

    downloads = tmp_path / "Downloads"
    monkeypatch.setattr(routes, "downloads_dir", lambda: downloads)
    body = {"items": [{"file": "徒步/shots/shot02.jpg", "name": "徒步 分镜2"}]}
    assert client.post("/api/videos/save-copy", json=body).json() == {"saved": ["徒步 分镜2.jpg"]}
    assert client.post("/api/videos/save-copy", json=body).json() == {"saved": ["徒步 分镜2-2.jpg"]}

    shown, opened = [], []
    monkeypatch.setattr(routes, "reveal", shown.append)
    monkeypatch.setattr(routes, "open_default", opened.append)
    assert client.post("/api/videos/reveal", json={"file": "徒步/shots/shot02.jpg"}).status_code == 200
    assert client.post("/api/videos/open-file", json={"file": "徒步/shots/shot02.jpg"}).status_code == 200
    assert shown == opened == [(root / "徒步" / "shots" / "shot02.jpg").resolve()]
    assert client.post("/api/videos/open-file", json={"file": "徒步/徒步.mp4"}).status_code == 404   # 只认图片
    assert client.post("/api/videos/save-copy", json={"items": [{"file": "../../x.jpg", "name": "x"}]}).status_code == 404
