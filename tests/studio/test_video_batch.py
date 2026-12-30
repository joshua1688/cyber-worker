"""视频页「管理」：一次删好几个（下载的、剧集、录像、剪好的），一次撤销全部放回。"""
import shutil
from pathlib import Path

import pytest
from test_schedule_api import client  # noqa: F401 —— 同一套假的工作室

from cyber_worker.automation.media import library


@pytest.fixture
def shelf(client, monkeypatch):  # noqa: F811
    bin_ = client.data / "bin"
    bin_.mkdir()

    def trash(path: Path) -> Path:
        to = bin_ / f"{len(list(bin_.iterdir()))}-{path.name}"
        return Path(shutil.move(str(path), str(to)))
    monkeypatch.setattr(library, "trash", trash)
    root = client.data / "videos"
    for name in ("海边日落", "夜市", "晚风巷/第1集", "晚风巷/第2集"):
        (root / name).mkdir(parents=True)
        (root / name / f"{Path(name).name}.mp4").write_text("{}")
        (root / name / library.INFO).write_text("{}")
    (root / "晚风巷" / library.SERIES).write_text('{"title": "晚风巷"}')
    day = client.data / "recordings" / "2026-12-20"
    day.mkdir(parents=True)
    (day / "查天气-101500.mp4").write_text("x")
    (day / "查天气-101500.json").write_text('{"game": "查天气", "title": "查天气", "started": "2026-12-20T10:15:00"}')
    return client


def left(c) -> list[str]:
    root = c.data / "videos"
    return sorted(p.stem for p in root.rglob("*.mp4"))


def run(c, name: str, **args):
    return c.post("/api/commands/run", json={"id": name, "args": args})


def test_several_kinds_go_together_and_come_back_with_one_undo(shelf):
    recording = shelf.get("/api/recordings").json()["items"][0]["id"]
    ids = [f"dl:{x['id']}" for x in shelf.get("/api/videos").json()["items"] if x["title"] != "夜市"]
    assert len(ids) == 3
    got = run(shelf, "video.trash", ids=[*ids, f"rec:{recording}"])
    assert got.status_code == 200 and "4 个" in got.json()["say"], got.text
    assert left(shelf) == ["夜市"] and not (shelf.data / "videos" / "晚风巷").exists()
    assert shelf.get("/api/recordings").json()["items"] == []
    back = run(shelf, "action.undo", id=got.json()["undo"])
    assert back.status_code == 200, back.text
    assert left(shelf) == ["夜市", "海边日落", "第1集", "第2集"]
    assert library.is_series(shelf.data / "videos" / "晚风巷")
    assert [x["id"] for x in shelf.get("/api/recordings").json()["items"]] == [recording]


def test_one_that_is_already_gone_does_not_stop_the_others(shelf):
    got = run(shelf, "video.trash", ids=["dl:没有/没有.mp4", "dl:夜市/夜市.mp4"])
    assert got.status_code == 200 and "1 个没删成" in got.json()["say"]
    assert "夜市" not in left(shelf)
    assert run(shelf, "video.trash", ids=["dl:没有/没有.mp4"]).status_code >= 400
    assert run(shelf, "video.trash").status_code >= 400


def test_the_assistant_names_them_and_a_series_name_means_all_its_episodes(shelf):
    got = run(shelf, "video.trash", names=["晚风巷", "夜市"])
    assert got.status_code == 200, got.text
    assert left(shelf) == ["海边日落"]
    assert run(shelf, "video.trash", names=["查天气"], kind="rec").status_code == 200
    assert shelf.get("/api/recordings").json()["items"] == []
