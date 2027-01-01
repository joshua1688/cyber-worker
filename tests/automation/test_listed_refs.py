"""翻过去的控件还能用原来的编号：认得回来才点，换了内容就不认；付钱、发送这些规矩照样拦。"""
import sys
from types import SimpleNamespace

import pytest

from cyber_worker.automation.agent import listed_refs
from cyber_worker.engine import planner
from cyber_worker.engine.planner import checks


def _s(**more):
    return planner.Situation("收藏第二套", screen=(("e1", "首页"),), listed={"e1": "首页", "e7": "♡", "e8": "立即支付"}, **more)


def test_a_ref_that_scrolled_away_is_accepted_but_paying_is_still_refused():
    assert checks.check({"tool": "click", "args": {"target": "e7"}}, _s()).args["target"] == "e7"
    with pytest.raises(checks.Rejected, match="付钱"):
        checks.check({"tool": "click", "args": {"target": "e8"}}, _s())
    with pytest.raises(checks.Rejected, match="画面上没有"):
        checks.check({"tool": "click", "args": {"target": "e99"}}, _s())


def test_the_gates_see_the_name_of_every_step():
    driver = SimpleNamespace(listed=lambda: {"e7": "♡", "e8": "发布"})
    seen = listed_refs.with_listed({"list": [{"tool": "click", "args": {"target": "e8"}}]}, (("e1", "首页"),), driver)
    assert seen == (("e1", "首页"), ("e8", "发布"))


def test_only_a_verified_control_comes_back():
    driver = SimpleNamespace(recall={"e7": "♡"}.get)
    assert listed_refs.recall({"target": "e7"}, {"e1": "首页"}, driver) == {"e1": "首页", "e7": "♡"}
    assert listed_refs.recall({"target": "e9"}, {"e1": "首页"}, driver) == {"e1": "首页"}
    assert listed_refs.recall({"target": "e9"}, {}, SimpleNamespace()) == {}  # 手机这类没有这个本事


@pytest.mark.skipif(sys.platform != "darwin", reason="只有 macOS 有这一层")
def test_a_reused_row_is_not_taken_for_the_old_one(monkeypatch):
    from cyber_worker.automation.io.mac import ax, listed
    window = SimpleNamespace(up=None)
    text = {}
    a, heart = SimpleNamespace(up=window), SimpleNamespace(up=window)
    text[id(a)], text[id(heart)] = "双湖 两室一厅", "♡"
    monkeypatch.setattr(ax, "frame_of", lambda e: (0, 0, 9, 9))
    monkeypatch.setattr(ax, "attr", lambda e, n: e.up)
    book = listed.Listed(lambda e: text[id(e)])
    texts = {"e1": "双湖 两室一厅", "e2": "♡"}
    book.remember(list(texts.items()), {"e1": a, "e2": heart}, texts, {"e1": 1, "e2": 1})
    assert book.recall("e2", window).label == "♡"
    assert book.recall("e2", SimpleNamespace(up=None, other=True)) is None  # 别的窗口
    text[id(a)] = "斜塘 一室一厅"  # 网页把这一行换成了另一套：心还是心，已经不是那一套的了
    assert book.recall("e2", window) is None
