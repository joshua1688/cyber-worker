"""电脑网页上接连往同一边滚：后面几屏程序接着滚，路上的控件带着编号交给模型。"""
from __future__ import annotations

import queue
from types import SimpleNamespace as NS

from cyber_worker.automation.agent import keep_scrolling


class Page:
    """一页长列表：每条一行字加一个「♡」，一屏露 5 条。"""

    def __init__(self, rows: int = 40, at: int = 5) -> None:
        self.rows, self.at, self.scrolls = rows, at, 0

    def page_frame(self):
        return (0.0, 0.0, 800.0, 500.0)

    def listed(self):
        return {}

    def view_height(self, _ref=None) -> float:
        return 500.0

    def scroll_fraction(self, _way, _target):
        return self.at / max(1, self.rows - 5)

    def elements(self):
        shown = range(self.at, min(self.rows, self.at + 5))
        return [x for i in shown for x in ((f"e{2 * i}", f"第 {i} 套，{2000 + i} 元"), (f"e{2 * i + 1}", "♡"))]

    def scroll_by(self, way, points):
        self.scrolls += 1
        self.at = max(0, min(self.rows - 5, self.at + round(points / 100) * (1 if way == "down" else -1)))


def play(page, names=("滚动 down", "滚动 down"), args=None, text="找一套便宜的收藏"):
    rt = NS(_sleep=lambda _s: None, _check=lambda: None, _inbox=queue.Queue(), _touch=lambda: None)
    run = NS(text=text, steps=[NS(name=n, failed=False) for n in names])
    done, viewed = ["滚动 down"], {}
    keep_scrolling.go_on(rt, run, NS(tool="scroll", args=args or {"direction": "down"}), page, done, viewed)
    return done[-1], "".join(viewed)


def test_it_reads_on_to_the_end_and_hands_over_every_row_with_its_own_refs():
    page = Page(rows=24)
    line, text = play(page)
    assert "已经到底" in line
    for i in range(10, 24):
        assert f"[e{2 * i}] 第 {i} 套，{2000 + i} 元；[e{2 * i + 1}] ♡" in text


def test_a_first_scroll_and_a_chosen_block_are_left_alone():
    for kw in ({"names": ("打开网页", "滚动 down")}, {"args": {"direction": "down", "target": "e3"}}):
        page = Page()
        play(page, **kw)
        assert page.scrolls == 0, kw


def test_a_very_long_page_stops_after_a_few_screens():
    page = Page(rows=4000)
    line, _ = play(page)
    assert page.scrolls <= 6 and "上面下面都还有" in line


def test_picking_the_best_of_a_list_scrolls_to_the_end_at_once():
    page = Page(rows=80)
    line, text = play(page, names=("打开网页", "滚动 down"), text="哪一套最便宜")
    assert "已经到底" in line and "第 79 套" in text


def test_the_screen_the_model_has_not_seen_yet_is_not_skipped():
    """模型滚完一下，程序马上接着滚：中间那一屏也要交给它。"""
    page = Page(rows=40, at=10)  # 模型上次看的是 5–9
    rt = NS(_sleep=lambda _s: None, _check=lambda: None, _inbox=queue.Queue(), _touch=lambda: None)
    told = frozenset(f"e{n}" for i in range(5, 11) for n in (2 * i, 2 * i + 1))
    run = NS(text="哪套最便宜", steps=[NS(name="滚动 down", failed=False)] * 2, told_refs=told)
    viewed = {}
    keep_scrolling.go_on(rt, run, NS(tool="scroll", args={"direction": "down"}), page, ["滚动 down"], viewed)
    text = "".join(viewed)
    assert "第 10 套" not in text and all(f"第 {i} 套，" in text for i in range(11, 40))


class Batches(Page):
    """一批 8 条，底下一个「加载更多」；都出来了就换成「没有更多了」。"""

    def __init__(self, total: int = 30, button: str = "加载更多") -> None:
        super().__init__(rows=8, at=3)
        self.total, self.button, self.clicks = total, button, 0

    def elements(self):
        end = [("more", self.button if self.rows < self.total else "没有更多了")] if self.at >= self.rows - 5 else []
        return super().elements() + end

    def click(self, ref):
        assert ref == "more"
        self.clicks += 1
        self.rows = min(self.total, self.rows + 8)


def test_load_more_is_pressed_until_the_list_is_whole():
    page = Batches()
    line, text = play(page, names=("打开网页", "滚动 down"), text="哪一套最便宜")
    assert page.clicks == 3 and "第 29 套" in text and "已经到底" in line and "点了 3 次「加载更多」" in line


def test_load_more_is_left_alone_when_nothing_is_compared_and_said_so():
    page = Batches()
    line, _ = play(page)
    assert page.clicks == 0 and "已经到底" not in line


def test_a_next_page_button_is_not_pressed_here():
    page = Batches(button="下一页")
    play(page, names=("打开网页", "滚动 down"), text="哪一套最便宜")
    assert page.clicks == 0
