"""see_image：看用户发来的图。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from cyber_worker.engine.planner import Rejected, Situation, check
from cyber_worker.flow.live import LiveRunner
from cyber_worker.flow.media import captures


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
    got = r._see_image(None, SimpleNamespace(args={"capture": rel, "ask": "几点的车"}, think=""))
    assert asked == [(b"\x89PNGfake", "几点的车")]
    assert "G123" in got and got.startswith("看了图")
    assert "失败" in r._see_image(None, SimpleNamespace(args={"capture": "2026-01-01/0000000000000000.png"}, think=""))
    blind = _runner(tmp_path, lambda data, ask: "")
    assert "没看出来" in blind._see_image(None, SimpleNamespace(args={"capture": rel}, think=""))


def test_see_image_needs_a_capture_id():
    s = Situation(task="这是啥（附图：截图编号 2026-12-11/0123456789abcdef.jpg）")
    d = check({"think": "看图", "tool": "see_image", "args": {"capture": "截图编号 2026-12-11/0123456789abcdef.jpg"}}, s)
    assert d.args["capture"] == "2026-12-11/0123456789abcdef.jpg"
    with pytest.raises(Rejected):
        check({"think": "看图", "tool": "see_image", "args": {"capture": "那张图"}}, s)
