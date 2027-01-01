"""网页里自己带滚动的小框：控件树里没有滚动区，靠「报了位置却看不见」的行找出来。"""
import sys
from types import SimpleNamespace as NS

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.automation.io.mac import ax, inner_scroll


@pytest.mark.parametrize(("shown", "row"), [
    ([True, True, False, False], 1),   # 往下还有：露着的最后一行
    ([False, False, True, True], 2),   # 滚到底了，藏的在上面：露着的第一行
    ([True, True], None),
    ([False, False], None),
])
def test_the_row_at_the_edge_of_the_box(shown, row):
    assert inner_scroll.edge_row(shown) == row


def _page(monkeypatch, rows, shown):
    """rows：{名字: 上边}；shown：那个位置上真显示着的名字。"""
    frames = {name: (100.0, float(y), 200.0, 20.0) for name, y in rows.items()}
    monkeypatch.setattr(inner_scroll, "rows_of", lambda page: list(frames.items()))
    monkeypatch.setattr(ax, "frame_of", lambda e: (0.0, 0.0, 800.0, 600.0))

    def at(_app, x, y, _):
        return 0, next((n for n in shown if frames[n][1] <= y <= frames[n][1] + 20), None)
    monkeypatch.setattr(ax, "AX", NS(AXUIElementGetPid=lambda e, _: (0, 1), AXUIElementCreateApplication=lambda pid: "app",
                                     AXUIElementCopyElementAtPosition=at))


def test_the_wheel_goes_to_the_box_that_still_hides_rows(monkeypatch):
    rows = {"标题": 50, "第 1 条": 100, "第 2 条": 140, "第 3 条": 180, "同意": 165}
    _page(monkeypatch, rows, ["标题", "第 1 条", "第 2 条", "同意"])
    assert inner_scroll.point("页面") == (130.0, 150.0)
    assert inner_scroll.point("页面", "第 3 条") == (130.0, 150.0)  # 指了藏着的那行，也是这个框
    assert inner_scroll.point("页面", "同意") is None


def test_a_plain_page_has_no_box(monkeypatch):
    _page(monkeypatch, {"标题": 50, "正文": 100, "右边一栏": 60}, ["标题", "正文", "右边一栏"])
    assert inner_scroll.point("页面") is None


def test_an_option_hidden_under_other_things_is_covered(monkeypatch):
    """命中的是它自己、它里面的字都算露着；是别的东西就是被挡住了。"""
    parents = {"江苏省的字": "江苏省", "详细地址": "页面"}
    monkeypatch.setattr(ax, "attr", lambda e, n: parents.get(e))
    for hit, hidden in {"江苏省": False, "江苏省的字": False, "详细地址": True}.items():
        monkeypatch.setattr(ax, "AX", NS(AXUIElementGetPid=lambda e, _: (0, 1), AXUIElementCreateApplication=lambda pid: "app",
                                         AXUIElementCopyElementAtPosition=lambda a, x, y, _, hit=hit: (0, hit)))
        assert inner_scroll.covered("江苏省", (0.0, 0.0, 100.0, 20.0)) is hidden
