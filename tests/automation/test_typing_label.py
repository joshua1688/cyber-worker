"""打字标签跟着输入光标，不跟着上一次点的地方（右边的发送按钮）。"""
from __future__ import annotations

import json
import threading
import types

import pytest

from cyber_worker.automation.agent.tools.screen import ScreenTools
from cyber_worker.automation.broadcast.cursor import CursorTrack, by_caret
from cyber_worker.automation.io.android import ui_tree
from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.live import Step

PHONE = (0.4, 0.05, 0.2, 0.8)  # 手机画面在整张画面的哪


def test_each_typed_piece_records_where_the_caret_is():
    worker = types.SimpleNamespace(run=types.SimpleNamespace(screen=(100, 0, 1000, 500)))
    r = types.SimpleNamespace(_w=worker, _lock=threading.Lock(), version=0)
    step, places = Step("回第 1 句", ""), [(600, 400, 0, 20), None]
    driver = types.SimpleNamespace(caret_rect=lambda: places.pop(0))
    ScreenTools._typed(r, step, "你好", driver)
    assert step.caret == pytest.approx((0.5, 0.8, 0.84))
    ScreenTools._typed(r, step, "呀", driver)  # 程序这次没报：不拿旧位置糊弄
    assert step.caret is None and step.typed == "你好呀"
    ScreenTools._typed(r, step, "。")
    assert step.typed == "你好呀。"


def test_the_label_sits_next_to_the_caret_inside_the_device():
    x, y = by_caret((0.45, 0.5, 0.53), PHONE, 60, 1920, 1080, 1.0)
    assert 0 < x - 60 - (0.45 * 1920 - 12) + 1 < 2 and 0 < y - 0.53 * 1080 < 30
    assert by_caret((0.59, 0.5, 0.53), PHONE, 60, 1920, 1080, 1.0)[0] + 60 <= 0.6 * 1920  # 靠右时不出设备的画面
    assert by_caret((0.59, 0.5, 0.53), PHONE, 300, 1920, 1080, 1.0)[0] > 0.59 * 1920  # 设备里放不下就不管设备的边
    assert by_caret((0.45, 0.95, 0.99), None, 60, 1920, 1080, 1.0)[1] < 0.95 * 1080  # 下面没地方，放上面


def test_labels_follow_what_is_being_used():
    """打字、在输入框里按键：跟输入光标；用了鼠标：跟鼠标。"""
    step, ops = Step("回第 1 句", "", "type"), []
    step.at, step.touch = (0.58, 0.5), PHONE
    track = CursorTrack(lambda: [step], ops=lambda: ops, sound=lambda: False)
    track.tick(0.0)
    step.typed, step.caret = "你好", (0.42, 0.5, 0.53)
    ops += [{"n": 1, "kind": "click"}, {"n": 2, "kind": "type", "text": "你好"}]
    state, _ = track.tick(0.1)
    assert state["typed"]["caret"] == step.caret and state["typed"]["touch"] == PHONE
    ops.append({"n": 3, "kind": "key", "label": "enter"})
    state, _ = track.tick(0.2)
    assert [t["caret"] for t in state["tags"] if t["row"] == 1] == [step.caret]
    ops += [{"n": 4, "kind": "click"}, {"n": 5, "kind": "key", "label": "esc"}]
    state, _ = track.tick(0.3)
    assert [t["caret"] for t in state["tags"] if t["row"] == 1] == [None]


def test_the_device_reports_the_caret_with_each_insert(monkeypatch):
    tree = ui_tree.UiTreeClient(types.SimpleNamespace(serial="S1"))
    answers = [{"ok": True, "caret": [90, 10, 90, 40]}, {"ok": True}, {"ok": False}]
    monkeypatch.setattr(tree, "_ask", lambda request: json.loads(json.dumps(answers.pop(0))))
    assert tree.insert("你") and tree.caret == (90, 10, 90, 40)
    assert tree.insert("好") and tree.caret is None
    assert not tree.insert("吗") and tree.caret is None


def test_a_mac_caret_is_right_after_the_last_character(monkeypatch):
    monkeypatch.setattr(ax, "attr", lambda element, name: (3, 0))
    monkeypatch.setattr(ax, "AX", types.SimpleNamespace(kAXValueCFRangeType=4, AXValueGetValue=lambda v, kind, _: (True, v)))
    monkeypatch.setattr(ax, "range_rect", lambda element, start, n: (10.0 * start, 5.0, 8.0, 16.0))
    assert ax.caret_rect(object()) == (28.0, 5.0, 0.0, 16.0)
    monkeypatch.setattr(ax, "attr", lambda element, name: None)
    assert ax.caret_rect(object()) is None
