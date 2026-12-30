"""手机上看视频：「在电脑上放」真的传到电脑的视频页；删除能撤销。走完整的路：手机门禁 → 工作室 → 电脑页面。"""
import shutil
import threading

import pytest
from fastapi.testclient import TestClient
from test_schedule_api import client  # noqa: F401 —— 同一套假的工作室

from cyber_worker.automation.media import library
from cyber_worker.studio import phone_access
from cyber_worker.studio.phone_access import PhoneAccess

BASE = "https://192.168.1.5:9443"
VIDEO = "海边日落/海边日落.mp4"


@pytest.fixture
def phone(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(phone_access, "lan_ip", lambda: "192.168.1.5")
    access = PhoneAccess(client.app, tmp_path / "lan", computer=lambda: "书房的电脑")
    monkeypatch.setattr(access, "open", lambda: True)
    monkeypatch.setattr(access, "fingerprint", lambda: "ab" * 20)
    got = TestClient(access.gate, base_url=BASE, client=("192.168.1.8", 5000), follow_redirects=False)
    code = access.invite().split("#c=")[1].split("&")[0]
    assert got.post("/pair", json={"code": code, "name": "Pixel 6"}).status_code == 200
    folder = client.data / "videos" / "海边日落"
    folder.mkdir(parents=True)
    for name in ("海边日落.mp4", "info.json", "cover.jpg"):
        (folder / name).write_text("{}")
    return got


def test_play_on_the_computer_reaches_its_video_page_with_the_same_second(client, phone, monkeypatch):  # noqa: F811
    bridge, seen = client.app.state.studio.actions.bridge, []

    def page(event: dict) -> None:  # 假的电脑视频页：收到就回执，不真的放
        seen.append(event)
        threading.Thread(target=bridge.ack, args=(event["key"], True)).start()

    monkeypatch.setattr(bridge, "_publish", page)
    got = phone.post("/api/commands/run", json={"id": "video.play", "args": {"id": VIDEO, "kind": "dl", "at": 83}})
    assert got.status_code == 200, got.text
    assert [(e["id"], e["args"]) for e in seen] == [("video.play", {"id": VIDEO, "kind": "dl", "at": 83})]


def test_delete_from_the_phone_can_be_undone(client, phone, monkeypatch):  # noqa: F811
    bin_ = client.data / "bin"
    bin_.mkdir()
    monkeypatch.setattr(library, "trash", lambda p: __import__("pathlib").Path(shutil.move(str(p), str(bin_ / p.name))))
    folder = client.data / "videos" / "海边日落"
    got = phone.post("/api/commands/run", json={"id": "video.delete", "args": {"id": VIDEO}})
    assert got.status_code == 200, got.text
    assert not folder.exists() and got.json()["undo"]
    back = phone.post("/api/commands/run", json={"id": "action.undo", "args": {"id": got.json()["undo"]}})
    assert back.status_code == 200, back.text
    assert (folder / "海边日落.mp4").exists()


def test_the_phone_hears_the_live_sound(client, phone):  # noqa: F811
    import time

    import numpy as np
    live = client.app.state.studio.live
    with phone.websocket_connect("wss://192.168.1.5:9443/api/assistant/audio") as ws:
        for _ in range(100):
            if live.audio.active:
                break
            time.sleep(0.02)
        live.audio.push(time.monotonic(), np.full((4800, 2), 1000, np.int16))
        assert np.any(np.frombuffer(ws.receive_bytes(), np.int16) == 1000)
    for _ in range(100):  # 手机走了：不再听，也就不用再收程序的声音
        if not live.audio.active:
            break
        time.sleep(0.02)
    assert not live.audio.active


def test_a_series_is_numbered_for_the_episode_picker(client, phone):  # noqa: F811
    from cyber_worker.automation.media.library import make_series, save_json
    series = make_series(client.data / "videos", "相亲记", "相亲记")
    for name, at in (("后下的", "2026-12-02"), ("先下的", "2026-12-01")):
        (series / name).mkdir()
        (series / name / f"{name}.mp4").write_text("x")
        save_json(series / name, "info.json", {"title": name, "at": at})
    got = {x["title"]: x.get("ep") for x in phone.get("/api/videos").json()["items"]}
    assert got["先下的"] == 1 and got["后下的"] == 2 and got["海边日落"] is None
