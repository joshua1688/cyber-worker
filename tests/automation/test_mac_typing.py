"""读不到控件的程序里打字：不碰真程序。"""
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.automation.io import mac_live as m


def test_typing_into_a_picture_only_window_sends_real_keys(monkeypatch):
    """读不到控件的程序（微信）没有输入框可找：点过的框就是焦点，发真的按键，不当成计算器去找「今」这个键。"""
    a = m.MacApp(capture=None)
    a._win, a._pid = "win", 3
    a._seen = {"e1": m.Spot((10.0, 10.0, 200.0, 30.0), "这一刻的想法...")}
    monkeypatch.setattr(m, "walk", lambda *a, **k: [])
    sent = []
    monkeypatch.setattr(a, "_post_text", sent.append)
    for ch in "今天":
        a.type_char(ch)
    assert sent == ["今", "天"]
