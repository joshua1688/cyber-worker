"""自动剪辑什么时候不出片：没东西可剪、离目标还差很远。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from cyber_worker.automation.media.auto_edit import __main__ as auto_edit


@pytest.fixture
def make(monkeypatch, tmp_path):
    """剪辑计划剩 kept 秒时怎么收尾。返回 (结果, 出没出片)。"""
    def run(kept, **kw):
        rendered = []
        p = SimpleNamespace(kept=kept, duration=100.0)
        monkeypatch.setattr(auto_edit, "_render", lambda *a: rendered.append(1) or kept)
        monkeypatch.setattr(auto_edit, "_finish", lambda *a: {"done": True})
        return auto_edit.outcome(Path("a.mp4"), tmp_path, p, [], None, True, **kw), bool(rendered)
    return run


def test_nothing_to_cut_saves_no_copy(make):
    got, rendered = make(100.0)
    assert got["nothing"] and not rendered


def test_far_over_the_target_asks_before_rendering(make, monkeypatch):
    monkeypatch.setattr(auto_edit, "_core_left", lambda *a: ["要紧的话"])
    got, rendered = make(80.0, target=20.0)
    assert got["choose"] and got["core"] == ["要紧的话"] and not rendered
    assert make(23.0, target=20.0) == ({"done": True}, True)  # 差一点：照样出片
    assert make(23.0, target=20.0, hard=True)[0]["choose"]    # 上限：一点也不能超
