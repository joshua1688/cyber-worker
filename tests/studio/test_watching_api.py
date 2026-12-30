"""播放器报观看数据：记到视频旁边，改名跟着走，列表和助手都看得到；手机也能报。"""
import json

from test_phone_video import VIDEO, phone  # noqa: F401
from test_schedule_api import client  # noqa: F401 —— 同一套假的工作室

BODY = {"kind": "dl", "id": VIDEO, "position": 60, "length": 60, "at": 5}


def _one(client):  # noqa: F811
    return client.get("/api/videos").json()["items"][0]


def test_computer_and_phone_add_up_and_a_rename_keeps_it(client, phone):  # noqa: F811
    folder = client.data / "videos" / "海边日落"
    (folder / "info.json").write_text(json.dumps({"title": "海边日落", "seconds": 60, "origin": {"author": "张三", "plays": 12}}))
    assert _one(client)["watch"] is None
    said = {**BODY, "seconds": 60, "media_seconds": 60}
    assert client.post("/api/watching", json={**said, "session": "a"}).status_code == 200
    later = {**said, "session": "b", "device": "phone", "position": 30, "at": 9}
    assert phone.post("/api/watching", json=later).status_code == 200
    got = _one(client)["watch"]
    assert (got["plays"], got["finishes"], got["t"], got["liking"]) == (2, 1, 30, 75)
    new = client.patch(f"/api/videos/{VIDEO}", json={"title": "看日落"}).json()["id"]
    assert _one(client)["id"] == new and _one(client)["watch"]["plays"] == 2
    from types import SimpleNamespace as NS

    from cyber_worker.studio.commands import video
    text = video.show(NS(st=client.app.state.studio))
    assert "看过 2 次，看完 1 次" in text and "作者 张三、播放 12" in text


def test_old_positions_move_over_and_missing_videos_are_skipped(client, phone):  # noqa: F811
    rows = [BODY, {**BODY, "id": "没了/没了.mp4"}, {**BODY, "id": "../state.db"}]
    assert client.post("/api/watching/positions", json=rows).json() == {"imported": 1}
    assert _one(client)["watch"]["t"] == 60 and _one(client)["watch"]["plays"] == 0


def test_bad_reports_are_refused(client, phone):  # noqa: F811
    said = {**BODY, "session": "a", "seconds": 1, "media_seconds": 1}
    assert client.post("/api/watching", json={**said, "seconds": -1}).status_code == 422
    assert client.post("/api/watching", json={**said, "id": "没了/没了.mp4"}).status_code == 404
