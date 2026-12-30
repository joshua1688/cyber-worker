"""设置 › 本地模型：按功能列出、下载（和助手共用一份）、停下、删除。不真的下：下载换成写几个小文件。"""

from __future__ import annotations

import threading
import time

import pytest
from studio_fakes import client  # noqa: F401 —— 共用的假 studio

from cyber_worker.infra import models
from cyber_worker.studio.routes import models as model_routes

TINY = models.Model("bge", "按意思找", "聊天时按意思挑表情包", (models.File("m.bin", 8, ("x",)),))


class _Packs:
    """资源包都装好了（测的是模型那部分；资源包自己的测试在 tests/infra/test_resources.py）。"""
    def status(self, keys):
        return {"state": "ok", "size": 0}

    def start(self, keys): ...
    def cancel(self, keys): ...
    def remove(self, keys): ...

    def used(self):
        return 0


@pytest.fixture(autouse=True)
def installed_packs(client):  # noqa: F811
    client.app.state.studio.packs = _Packs()


@pytest.fixture
def slow(monkeypatch):
    """下载要等 gate 放行；calls 记下真下了几次。"""
    gate, calls = threading.Event(), []

    def fake(root, key, progress=lambda g, t: None, stop=lambda: False):
        calls.append(key)
        progress(4, 8)
        while not gate.wait(0.02):
            if stop():
                raise models.ModelUnavailable("停下了")
        d = models.folder(root, key)
        d.mkdir(parents=True, exist_ok=True)
        (d / "m.bin").write_bytes(b"12345678")
        progress(8, 8)
        return d

    monkeypatch.setitem(models.MODELS, "bge", TINY)
    monkeypatch.setattr(models, "download", fake)
    return gate, calls


def state(c, fid="stickers"):
    return next(f for f in c.get("/api/models").json()["features"] if f["id"] == fid)


def wait(c, want, fid="stickers"):
    end = time.time() + 3
    while time.time() < end:
        if (got := state(c, fid))["state"] == want:
            return got
        time.sleep(0.02)
    raise AssertionError(f"没等到 {want}：{state(c, fid)}")


def test_features_are_listed_without_model_names(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(model_routes, "supported", lambda: True)
    got = client.get("/api/models").json()
    assert [f["title"] for f in got["features"]] == [
        "视频分析", "语音识别", "语音播报", "认整体", "以图搜图", "文字搜图", "发表情包", "移动设备"]
    assert all(f["state"] == "no" and f["size"] > 0 for f in got["features"])


def test_download_shows_progress_then_done(client, slow):  # noqa: F811
    gate, calls = slow
    client.post("/api/models/stickers")
    going = wait(client, "go")
    assert going["got"] == 4 and going["total"] == 8
    gate.set()
    assert wait(client, "ok")["size"] == 8 and calls == ["bge"]


def test_the_assistant_and_the_page_share_one_download(client, slow):  # noqa: F811
    gate, calls = slow
    client.post("/api/models/stickers")
    wait(client, "go")
    shelf = client.app.state.studio.models
    t = threading.Thread(target=shelf.download, args=("bge",))  # 助手那边也要这个模型
    t.start()
    time.sleep(0.1)
    gate.set()
    t.join(3)
    assert calls == ["bge"]  # 只下了一份


def test_stop_and_delete(client, slow):  # noqa: F811
    gate, _ = slow
    client.post("/api/models/stickers")
    wait(client, "go")
    client.post("/api/models/stickers/cancel")
    assert wait(client, "no")["state"] == "no"  # 停下不算失败
    client.post("/api/models/stickers")
    gate.set()
    wait(client, "ok")
    client.delete("/api/models/stickers")
    assert state(client)["state"] == "no"


def test_unknown_feature(client):  # noqa: F811
    assert client.post("/api/models/nope").status_code == 404


def test_stickers_ask_to_download_only_once(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from cyber_worker.studio.wiring import stickers
    monkeypatch.setattr(stickers, "offered", lambda emoji: True)
    kit = stickers.StickerKit(SimpleNamespace(user_data=tmp_path, persona_store=None))
    assert kit.ask_first() and not kit.ask_first()  # 表情包图片（资源包）和模型都没有：第一次问，之后不再问
    (tmp_path / "stickers").mkdir()
    (tmp_path / "stickers" / "index.json").write_text("[]")
    monkeypatch.setattr(stickers.models, "ready", lambda root, key: True)
    (tmp_path / stickers.StickerKit.ASKED).unlink()
    assert not kit.ask_first()  # 图片和模型都有了：不问


def test_video_row_counts_only_its_own_size_and_shares_speech(client, monkeypatch):  # noqa: F811
    for key in ("shots", "speech", "speakers"):
        size = 8 if key == "speech" else 2
        monkeypatch.setitem(models.MODELS, key, models.Model(key, key, key, (models.File("m.bin", size, ("x",)),)))
    root = client.app.state.studio.models.root
    for key in ("shots", "speech", "speakers"):
        d = models.folder(root, key)
        d.mkdir(parents=True, exist_ok=True)
        (d / "m.bin").write_bytes(b"x" * models.MODELS[key].size)
    v = state(client, "video")
    assert v["state"] == "ok" and v["size"] == 4  # 分镜 + 分说话人，语音识别算在它自己那一行
    assert client.delete("/api/models/speech").status_code == 200  # 共用的也能删
    assert state(client, "video")["state"] == "no"  # 缺了语音识别：视频分析要再点下载补上
    assert client.delete("/api/models/video").status_code == 200
    assert not models.ready(root, "shots")


def test_voice_is_not_offered_where_it_cannot_run(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(model_routes, "supported", lambda: False)
    assert "voice" not in [f["id"] for f in client.get("/api/models").json()["features"]]
