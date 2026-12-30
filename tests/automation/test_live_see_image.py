"""see_image：看用户发来的图。"""
from __future__ import annotations

from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from cyber_worker.automation.live import LiveRunner
from cyber_worker.automation.media import captures
from cyber_worker.engine.planner import Rejected, Situation, check


def _runner(tmp_path, see):
    r = LiveRunner(None)
    r.capture_dir = tmp_path
    r.see = see
    r._begin = lambda *a, **k: None
    return r


def test_see_image_hands_the_picture_to_the_model(tmp_path):
    rel = captures.save(tmp_path, b"\x89PNGfake", ".png", "chat")
    asked = []
    r = _runner(tmp_path, lambda data, ask: asked.append((data, ask)) or "一张火车票，G123，3 号 9:05 开")
    got = r._see_image(None, SimpleNamespace(args={"captures": [rel], "ask": "几点的车"}, think=""))
    assert asked == [(b"\x89PNGfake", "几点的车")]
    assert "G123" in got and got.startswith("看了图")
    assert "失败" in r._see_image(None, SimpleNamespace(args={"captures": ["2026-01-01/0000000000000000.png"]}, think=""))
    blind = _runner(tmp_path, lambda data, ask: "")
    assert "没看出来" in blind._see_image(None, SimpleNamespace(args={"captures": [rel]}, think=""))


def test_see_image_needs_a_capture_id():
    s = Situation(task="这是啥（附图：截图编号 2026-12-11/0123456789abcdef.jpg）")
    d = check({"think": "看图", "tool": "see_image", "args": {"capture": "截图编号 2026-12-11/0123456789abcdef.jpg"}}, s)
    assert d.args["captures"] == ["2026-12-11/0123456789abcdef.jpg"]
    with pytest.raises(Rejected):
        check({"think": "看图", "tool": "see_image", "args": {"capture": "那张图"}}, s)


def test_several_pictures_are_seen_together_and_shrunk(tmp_path):
    big = [cv2.imencode(".jpg", np.full((3000, 2000, 3), v, np.uint8))[1].tobytes() for v in (40, 200)]
    rels = [captures.save(tmp_path, b, ".jpg", "chat") for b in big]
    asked = []
    r = _runner(tmp_path, lambda data, ask: asked.append(data) or "第 2 张好看")
    assert "第 2 张好看" in r._see_image(None, SimpleNamespace(args={"captures": rels, "ask": "哪张好看"}, think=""))
    assert len(asked) == 1 and len(asked[0]) == 2
    assert all(max(cv2.imdecode(np.frombuffer(b, np.uint8), 1).shape) == 1024 for b in asked[0])


def test_captures_keep_their_order_and_have_a_limit():
    ids = [f"2026-12-11/{n:016x}.jpg" for n in range(10)]
    s = Situation(task="哪张好看")
    look = lambda x: check({"think": "看图", "tool": "see_image", "args": {"captures": x}}, s)  # noqa: E731
    assert look([ids[1], f"截图编号 {ids[0]}", ids[1]]).args["captures"] == [ids[1], ids[0]]
    for bad in (ids, [ids[0], "第二张"], []):
        with pytest.raises(Rejected):
            look(bad)
