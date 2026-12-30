"""glance：看一眼用户开着的窗口（原地截图，不搬）。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from cyber_worker.automation.io.mac import glance as mac_glance
from cyber_worker.automation.live import LiveError, LiveRunner
from cyber_worker.engine.planner import Rejected, Situation, check


def _runner(tmp_path, monkeypatch, see):
    r = LiveRunner(None)
    r.capture_dir, r.glance_file, r.see = tmp_path / "caps", tmp_path / "glance_ok.json", see
    r._begin = lambda *a, **k: None
    r.ops = []
    r._op = lambda run, kind, info, at=None: r.ops.append((kind, info))
    monkeypatch.setattr(mac_glance, "look", lambda program, window="": (b"\x89PNGshot", "Google Chrome", "B站"))
    return r


def test_glance_hands_the_window_to_the_model_and_remembers_the_program(tmp_path, monkeypatch):
    asked = []
    r = _runner(tmp_path, monkeypatch, lambda data, ask: asked.append((data, ask)) or "在放一个讲数学猜想的视频")
    got = r._glance(None, SimpleNamespace(args={"program": "Google Chrome", "ask": "在放什么"}, think=""))
    assert asked == [(b"\x89PNGshot", "在放什么")] and "数学猜想" in got and "截图编号" in got
    assert r.glance_ok() == ("Google Chrome",) and r.ops == [("shutter", {})]  # 截了用户的窗口：响一声
    monkeypatch.setattr(mac_glance, "look", lambda *a: (_ for _ in ()).throw(LiveError("「QQ」没有开着")))
    assert "失败" in r._glance(None, SimpleNamespace(args={"program": "QQ"}, think="")) and len(r.ops) == 1
    assert r.glance_ok() == ("Google Chrome",)  # 没看成的不记


def test_glance_needs_the_user_to_name_or_have_allowed_the_program():
    raw = {"tool": "glance", "args": {"program": "Google Chrome", "ask": "在放什么"}, "think": "看一眼"}
    with pytest.raises(Rejected, match="ask_user"):
        check(raw, Situation(task="我屏幕上播的是谁"))
    assert check(raw, Situation(task="我chrome里播的是谁")).args["program"] == "Google Chrome"
    assert check(raw, Situation(task="我屏幕上播的是谁", glance_ok=("Google Chrome",))).tool == "glance"
    asked = Situation(task="我屏幕上播的是谁", done=("问了用户「看哪个窗口？」，用户回答：Google Chrome",))
    assert check(raw, asked).tool == "glance"


def test_a_blank_window_is_skipped_for_the_next_one(monkeypatch):
    import cv2
    import numpy as np
    white = cv2.imencode(".png", np.full((50, 50), 255, np.uint8))[1].tobytes()
    picture = cv2.imencode(".png", np.tile(np.arange(50, dtype=np.uint8) * 5, (50, 1)))[1].tobytes()
    monkeypatch.setattr(mac_glance, "find_windows", lambda t, w="": ([(1, ""), (2, "手机")], "手机"))
    monkeypatch.setattr(mac_glance, "capture", lambda wid: white if wid == 1 else picture)
    assert mac_glance.look("手机") == (picture, "手机", "手机")
