"""分页的列表：读完这一页才点「下一页」，翻到最后一页为止；一直有新内容不算原地重复。"""
from types import SimpleNamespace as NS

import pytest

from cyber_worker.automation.agent import page_turn
from cyber_worker.automation.agent.guards.progress import Stuck, brought_new
from cyber_worker.automation.agent.tools import read_scroll
from cyber_worker.automation.live import LiveRunner, Run


class _Pages:
    """每页 3 行、不用滚的表格，下面一个「下一页」：点了原地换内容；最后一页是灰的（或者点了没反应）。"""

    def __init__(self, pages: int = 4, greyed: bool = True) -> None:
        self.pages, self.greyed, self.at, self.clicks = pages, greyed, 0, 0

    def elements(self):
        last = self.at == self.pages - 1
        rows = [(f"e{i}", f"书{self.at * 3 + i} | 同学{self.at * 3 + i} 借走了") for i in range(3)]
        return [("t", "借阅记录"), *rows, ("n", "下一页（灰的，按不了）" if last and self.greyed else "下一页")]

    def groups(self):
        return {f"e{i}": i for i in range(3)}

    def rect(self, ref):
        return (0.0, {"t": 0.0, "n": 300.0}.get(ref, 50.0 + int(ref[1:] or 0) * 50 if ref[0] == "e" else 0.0), 300.0, 40.0)

    def frame(self):
        return (0.0, 0.0, 400.0, 400.0)

    def view_height(self, ref=None):
        return 400.0

    def scroll_by(self, direction, points, ref=None):
        pass

    scroll = scroll_by

    def click(self, ref):
        self.clicks += 1
        self.at = min(self.at + 1, self.pages - 1)

    def app_name(self):
        return "图书角"


@pytest.mark.parametrize(("greyed", "clicks"), [(True, 3), (False, 4)])
def test_every_page_is_read_and_the_last_one_ends_it(monkeypatch, greyed, clicks):
    monkeypatch.setattr(read_scroll, "READ_SETTLE", 0.02)
    d, viewed = _Pages(greyed=greyed), {}
    LiveRunner(None, sleep=lambda s: None)._read_all(Run("r", "看记录"), NS(args={}, think=""), d, viewed)
    assert d.clicks == clicks
    assert [k for k in viewed if k.startswith("书")] == [f"书{i} | 同学{i} 借走了" for i in range(12)]


def test_a_pager_above_the_list_waits_until_the_list_is_read():
    d = _Pages()
    got = [("e2", "书2 | 同学2 借走了")]
    assert page_turn.due(d, "n", got) and not page_turn.due(d, "t", got)


def test_turning_pages_with_new_rows_is_progress():
    turned = "点击 e363（下一页）（新出现：神奇校车）"
    assert brought_new([turned])
    assert not brought_new(["点击 e9（换一张）（新出现：神奇校车）"])
    stuck = Stuck()
    assert not any(stuck.after("click", "e363", turned, fresh=brought_new([turned])) for _ in range(12))


class _Growing(_Pages):
    """一次多出 5 行的表格，底下一直是同一个「加载更多」；全出来以后按钮没了，或者还在、点了没反应。"""

    def __init__(self, total: int = 20, goes: bool = True) -> None:
        self.total, self.goes, self.shown, self.top, self.clicks = total, goes, 5, 0.0, 0

    def _layout(self):
        rows = [(f"e{i}", f"书{i} | 同学{i} 借走了", i * 50.0) for i in range(self.shown)]
        more = [] if self.goes and self.shown >= self.total else [("n", "加载更多", self.shown * 50.0)]
        return [(r, t, y - self.top) for r, t, y in rows + more]

    def elements(self):
        return [(r, t) for r, t, y in self._layout() if -10 <= y <= 360]

    def groups(self):
        return {f"e{i}": i for i in range(self.shown)}

    def rect(self, ref):
        return next(((0.0, y, 300.0, 40.0) for r, _, y in self._layout() if r == ref), None)

    def scroll_by(self, direction, points, ref=None):
        end = max(0.0, self.shown * 50.0 + 50 - 400)
        self.top = max(0.0, min(end, self.top + (points if direction == "down" else -points)))

    scroll = scroll_by

    def click(self, ref):
        self.clicks += 1
        self.shown = min(self.total, self.shown + 5)


@pytest.mark.parametrize(("goes", "clicks"), [(True, 3), (False, 4)])
def test_load_more_is_pressed_until_nothing_new_comes(monkeypatch, goes, clicks):
    monkeypatch.setattr(read_scroll, "READ_SETTLE", 0.02)
    d, viewed = _Growing(goes=goes), {}
    LiveRunner(None, sleep=lambda s: None)._read_all(Run("r", "看记录"), NS(args={}, think=""), d, viewed)
    assert d.shown == 20 and d.clicks == clicks
    assert [k for k in viewed if k.startswith("书")] == [f"书{i} | 同学{i} 借走了" for i in range(20)]


def test_a_table_on_every_page_the_program_turned_is_kept(monkeypatch):
    """程序自己翻的页也要记进表里：只有首尾两页的话，照它数出来的就少了。"""
    monkeypatch.setattr(read_scroll, "READ_SETTLE", 0.02)
    d, run = _Pages(pages=5), Run("r", "看记录")
    d.table_rows = lambda: [["书名", "同学"], *([f"书{d.at * 3 + i}", f"同学{d.at * 3 + i}"] for i in range(3))]
    said = LiveRunner(None, sleep=lambda s: None)._read_all(run, NS(args={}, think=""), d, {})
    assert [r[0] for r in run.screen_table.rows] == [f"书{i}" for i in range(15)]
    assert "15 行程序都记下了，下一步直接用 calc" in str(said)
