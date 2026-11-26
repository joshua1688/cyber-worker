"""设置 › 本地模型：按功能列出、下载（和助手共用一份）、停下、删除。不真的下：下载换成写几个小文件。"""

from __future__ import annotations

import threading
import time

import pytest
from test_studio_api import client  # noqa: F401 —— 共用的假 studio

from cyber_worker.infra import models

TINY = models.Model("bge", "按意思找", "聊天时按意思挑表情包", (models.File("m.bin", 8, ("x",)),))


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


def test_features_are_listed_without_model_names(client):  # noqa: F811
    got = client.get("/api/models").json()
    assert [f["title"] for f in got["features"]] == ["视频分析", "以图搜图", "文字搜图", "聊天发表情包"]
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
    kit = stickers._StickerKit(SimpleNamespace(user_data=tmp_path, persona_store=None))
    assert not kit.ask_first()  # 没有表情包库：不问
    (tmp_path / "stickers").mkdir()
    (tmp_path / "stickers" / "index.json").write_text("[]")
    assert kit.ask_first() and not kit.ask_first()  # 第一次问，之后不再问
