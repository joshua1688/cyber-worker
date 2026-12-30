"""视频页「剪好的视频」接口：列表、播放、原片（核对时切过去）、剪辑计划；原片删了就不能切。"""
from __future__ import annotations

import json
import random

import numpy as np
from fakes import FakeActivity, FakeHotkeys, FakeIO
from fastapi.testclient import TestClient
from studio_fakes import fake_clicks, fake_listen, win_config

from cyber_worker.automation.executor import Executor
from cyber_worker.automation.io.hotkeys import HotkeyManager
from cyber_worker.automation.media.auto_edit import covers
from cyber_worker.automation.runner import Runner
from cyber_worker.automation.screenshot.storage import ScreenshotStorage
from cyber_worker.bootstrap import App
from cyber_worker.infra.sqlite.audit_store import SqliteAuditStore
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.studio.server import create_app


def _frame(seed):
    blocks = np.random.default_rng(seed).integers(60, 200, (18, 32, 3), np.uint8)
    return np.kron(blocks, np.ones((40, 40, 1), np.uint8))


def test_edited_videos_api(tmp_path):
    data = tmp_path / "user_data"
    conn = connect(data / "state.db")
    io, executor = FakeIO(), Executor(FakeActivity(), poll_interval=0.01)
    storage, audit = ScreenshotStorage(data / "screenshots"), SqliteAuditStore(conn)
    app = App(config=win_config(data), io=io, activity=executor.activity, storage=storage, audit=audit,
              runner=Runner(io, storage, audit, rng=random.Random(0), sleep=lambda s: None), executor=executor,
              listen=fake_listen, wait_click=fake_clicks(), hotkeys=HotkeyManager(FakeHotkeys(), platform="win32"),
              config_path=tmp_path / "config.toml")
    source = data / "videos" / "徒步" / "徒步.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"src")
    folder = data / "edits" / "徒步"
    folder.mkdir(parents=True)
    (folder / "徒步.mp4").write_bytes(b"cut")
    (folder / "info.json").write_text(json.dumps({"title": "徒步", "at": "2026-11-25T12:00:00"}))
    (folder / "edit.json").write_text(json.dumps({"duration": 9.0, "kept": 7.0, "spans": [[0, 7]], "ff": [],
                                                  "removed": [{"from": 7, "to": 9, "kind": "pause", "out": 7}],
                                                  "source": str(source)}))
    try:
        with TestClient(create_app(app, run_idle_sec=0), base_url="http://127.0.0.1:9999") as c:
            items = c.get("/api/edits").json()["items"]
            assert [(i["id"], i["seconds"], i["source_seconds"], i["counts"], i["source"]) for i in items] == \
                [("徒步", 7.0, 9.0, {"pause": 1}, True)]
            assert c.get("/api/edits/file/徒步").content == b"cut"
            assert c.get("/api/edits/source/徒步").content == b"src"
            assert c.get("/api/edits/plan/徒步").json()["source_ok"] is True
            assert c.get("/api/edits/file/..%2F..%2Fstate.db").status_code == 404
            assert c.get("/api/edits").json()["items"][0]["cover_title"] == ""
            covers.make(folder, [_frame(1), _frame(2)], "徒步 迷路了", "")
            meta = covers.load(folder)
            run = lambda **a: c.post("/api/commands/run", json={"id": "edit.cover", "args": {"id": "徒步", **a}})  # noqa: E731
            title = lambda: c.get("/api/edits").json()["items"][0]["cover_title"]  # noqa: E731
            assert title() == "徒步 迷路了"
            assert run(lines=["山里走丢", "三小时"], key="走丢").status_code == 200 and title() == "山里走丢 三小时"
            assert run(next="title").status_code == 200 and title() == "徒步 迷路了"
            assert run(next="frame").status_code == 200 and covers.load(folder)["frame"] == 1
            assert run(lines=["这一行实在是写得太长太长了"]).status_code != 200
            assert len(meta["frames"]) == 2
            source.unlink()  # 原片删了：核对时不能切到原片
            assert c.get("/api/edits/plan/徒步").json()["source_ok"] is False
            assert c.get("/api/edits/source/徒步").status_code == 404
    finally:
        executor.shutdown()
