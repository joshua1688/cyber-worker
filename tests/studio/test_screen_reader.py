"""读画面上的字：整理错了不能把大半的字丢掉。"""
from types import SimpleNamespace as NS

import numpy as np

from cyber_worker.automation.vision import read, records
from cyber_worker.automation.vision.ocr import TextBox
from cyber_worker.studio import server

LINES = [TextBox("约会议", 10, 10, 60, 20, 0.9), TextBox("9:00", 10, 50, 40, 20, 0.9), TextBox("忙", 90, 50, 20, 20, 0.9)]


def _read(monkeypatch, blocks):
    monkeypatch.setattr(records, "read_records", lambda *_a: None)
    monkeypatch.setattr(read, "read_region", lambda *_a, **_k: blocks)
    ocr = NS(read=lambda _i: LINES, read_line=None)
    return [b[0] for b in server._blocks(NS(runner=NS(ocr=ocr)), np.zeros((200, 200, 3), np.uint8))]


def test_a_page_mistaken_for_a_chat_keeps_all_its_words(monkeypatch):
    for wrong in (read.Block("text", "约", 10, 10, 60, 20), read.Block("text", "//a", 10, 10, 60, 20, who="http")):
        assert _read(monkeypatch, [wrong]) == ["约会议", "9:00  忙"]


def test_a_real_chat_keeps_who_said_it(monkeypatch):
    said = [read.Block("text", "好", 10, y, 60, 20, who=who) for y, who in ((10, "张三"), (50, "李四"))]
    assert _read(monkeypatch, said) == ["张三：好", "李四：好"]
