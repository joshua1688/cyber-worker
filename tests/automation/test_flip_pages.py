"""用户说好翻几个：第一个之后由程序接着翻，每页的字一次交给模型。"""
from __future__ import annotations

import queue
import threading
from types import SimpleNamespace as NS

import pytest

from cyber_worker.automation.agent import flip_pages
from cyber_worker.automation.agent.paging import PageCount
from cyber_worker.automation.io.android.pager import Page, turned

TABS = ["首页", "消息"]
LINE = "手指往上划（程序数的：这是翻到的第 1 个，开始时屏上那个不算）（新出现：甲）"


class Phone:
    def __init__(self, pages: int = 40, popup_at: int = 0) -> None:
        self.pages, self.at, self.popup_at, self.fingers = pages, 1, popup_at, []

    def finger_swipe(self, way, start=None, length=None):
        self.fingers.append(way)
        self.at = min(self.at + 1, self.pages)

    def _own(self):
        return [f"作者{self.at}", f"标题{self.at}", f"配乐{self.at}"]

    def page_shown(self, _way):
        return None if self.at == self.popup_at else Page("app", True, frozenset(self._own()))

    page_turned = staticmethod(turned)

    def pulse(self):
        return tuple((w, (0, 0, 1, 1)) for w in [*TABS, *self._own()])


def play(phone, text, tool="swipe", way="up", last=LINE, inbox=()):
    rt = NS(_sleep=lambda _s: None, _check=lambda: None, _inbox=queue.Queue(), _touch=lambda: None, _cancel=threading.Event())
    for x in inbox:
        rt._inbox.put(x)
    run = NS(text=text, steps=[NS(name="往上划", failed=False)], pages=PageCount({("app", True): [1, 1, 0]}))
    done, viewed = [last], {}
    flip_pages.go_on(rt, run, NS(tool=tool, args={"direction": way}), phone, done, viewed)
    return done[-1], run, viewed


@pytest.mark.parametrize(("tool", "way"), [("swipe", "up"), ("scroll", "down")])
def test_the_rest_are_flipped_and_every_page_is_told(tool, way):
    phone = Phone()
    line, run, viewed = play(phone, "往下刷 20 条，挑出最好笑的 5 条", tool, way)
    assert phone.fingers == ["up"] * 19 and run.pages.most == 20
    assert all(f"第 {n} 个：作者{n}｜标题{n}" in line for n in range(1, 21))
    assert "首页" not in line and "标题7" in viewed


@pytest.mark.parametrize("text", ["往下刷视频", "刷 20 个，中间挑 4 个看评论", "往下刷一个视频"])
def test_left_to_the_model_when_no_count_or_something_to_do_on_the_way(text):
    phone = Phone()
    line, _, _ = play(phone, text)
    assert not phone.fingers and line == LINE


def test_a_list_scroll_is_not_flipped():
    phone = Phone()
    play(phone, "往下刷 20 条", "scroll", "down", last="滚动 down（手指往上划）")
    assert not phone.fingers


def test_a_popup_or_the_end_hands_back_with_the_reason():
    line, run, _ = play(Phone(popup_at=5), "往下刷 20 条")
    assert "先处理它" in line and run.pages.most < 20
    line, run, _ = play(Phone(pages=4), "往下刷 20 条")
    assert run.pages.most == 4 and "到头了" in line and "接着翻了 3 个" in line


def test_the_user_speaking_stops_it():
    phone = Phone()
    play(phone, "往下刷 20 条", inbox=["停一下"])
    assert not phone.fingers
