"""读长内容认到底：界面报了到底就停，不空滚；接着加载出来的照样往下读；不报的照旧。"""
import pytest
from test_read_scroll import _Feed, _read

from cyber_worker.automation.agent import list_end
from cyber_worker.automation.agent.tools import read_scroll
from cyber_worker.automation.agent.tools.read import keep_in_order


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    monkeypatch.setattr(read_scroll, "READ_SETTLE", 0.02)
    monkeypatch.setattr(list_end, "LOAD_GRACE", 0.02)


class _Count(_Feed):
    """数一数到底以后又白滚了几下。"""

    wasted = 0

    def scroll_by(self, direction, points, ref=None):
        self.wasted += direction == "down" and self.pos >= len(self.rows) * 100.0 - 400
        super().scroll_by(direction, points, ref)


class _Tells(_Count):
    """触屏应用：自己报还能不能往下滚；到底以后再加载一次。"""

    more = 0

    def at_edge(self, direction):
        end = self.pos >= len(self.rows) * 100.0 - 400
        if end and self.more:
            self.rows += [f"用户{i} | 后来{i} 才加载的" for i in range(100, 100 + self.more)]
            self.more = 0
        return end


class _Bar(_Count):
    """电脑窗口：看得到滚动条。stuck：外面的滚动条一直停在底，里面另有一块在滚。"""

    stuck = False

    def scroll_fraction(self, _way="down"):
        return 1.0 if self.stuck else self.pos / (len(self.rows) * 100.0 - 400)


@pytest.mark.parametrize("kind", [_Tells, _Bar])
def test_the_end_the_screen_reports_takes_one_scroll_to_confirm(kind):
    d, plain = kind(n=16), _Count(n=16)
    _r, _run, said = _read(d)
    assert "到头了" in said and d.wasted == 1
    _read(plain)
    assert plain.wasted > 0  # 界面不报的：照旧靠滚了不动来认


def test_what_loads_after_the_end_is_still_read():
    d = _Tells(n=16)
    d.more = 8
    _r, run, said = _read(d)
    assert "到头了" in said and any("后来107" in f["text"] for f in run.feed)


def test_an_outer_bar_that_never_moves_is_not_trusted():
    d = _Bar(n=30)
    d.stuck = True
    _r, run, _said = _read(d)
    assert any("评论29" in f["text"] for f in run.feed)


class _Slow(_Bar):
    """到底以后写着「加载中」，看过几眼才把下一批放出来。"""

    looks, more = 0, 8

    def elements(self):
        out = super().elements()
        if self.more and self.pos >= len(self.rows) * 100.0 - 400:
            self.looks += 1
            if self.looks > 12:
                self.rows += [f"用户{i} | 后来{i} 才加载的" for i in range(100, 100 + self.more)]
                self.more = 0
            else:
                out.append(("load", "加载中…"))
        return out


def test_a_slow_batch_is_waited_for_while_the_page_says_loading():
    d = _Slow(n=16)
    _r, run, said = _read(d)
    assert "到头了" in said and any("后来107" in f["text"] for f in run.feed)


class _Lies(_Tells):
    """应用一直报到底，其实还能往下滚。"""

    def at_edge(self, direction):
        return True


def test_an_end_that_still_scrolls_to_new_rows_is_not_the_end():
    _r, run, _said = _read(_Lies(n=30))
    assert any("评论29" in f["text"] for f in run.feed)


def test_a_ticker_that_keeps_changing_does_not_hide_the_end():
    row = {f"e{i}": f"第 {i} 条" for i in range(8)}
    assert list_end.unchanged({**row, "t": "公告 1"}, {**row, "t": "公告 2"})
    assert not list_end.unchanged(row, {f"e{i}": f"第 {i} 条" for i in range(5, 13)})


class _Login(_Feed):
    """点开第 5 楼的回复跳去整页的登录；touch：能按返回退出来。"""

    asks, can_back = False, True

    def touch(self):
        return self.can_back

    def elements(self):
        return [("l1", "微信登录"), ("l2", "手机登录")] if self.asks else super().elements()

    def click(self, ref):
        super().click(ref)
        self.asks = ref == "r5"

    def press_key(self, _key):
        self.asks = False


def test_a_login_page_that_pops_up_is_not_the_end():
    d = _Login(n=16)
    _r, run, said = _read(d)
    assert "到头了" in said and "退回来接着读" in said and any("评论15" in f["text"] for f in run.feed)
    assert d.clicks.count("r5") == 1 and "r10" not in d.clicks
    stuck = _Login(n=16)
    stuck.can_back = False
    _r, run, said = _read(stuck)
    assert "到头了" not in said and "后面的没读到" in said and not any("登录" in f["text"] for f in run.feed)


def test_one_character_items_are_kept():
    viewed: dict[str, None] = {}
    keep_in_order(viewed, ["用料", "葱", "盐", "9", "x", "·"])
    assert list(viewed) == ["用料", "葱", "盐", "9"]
