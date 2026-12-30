"""后台滚不动的程序（微信）：试出能滚的办法（到前台、按行）记住，之后直接用，不再白试。"""

import sys

import numpy as np
import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.automation.io.mac import app_scroll, app_touch


class App(app_scroll.ScrollMixin, app_touch.TouchMixin):
    """只有前台才认滚轮的程序。"""

    def __init__(self, bundle, front_only=True):
        self._now = {"bundle": bundle}
        self.front, self.front_only, self.top, self.flicks, self.fronted = False, front_only, 0, [], 0
        self.ops, self._unsure = [], None

    def _content_point(self):
        return (10.0, 10.0)

    def scroll_point(self, ref=None):
        return self._content_point()

    def _op(self, kind, info):
        self.ops.append(kind)

    def _while_front(self, act):
        self.fronted += 1
        self.front = True
        act()
        self.front = False

    def _flick(self, at, sign, total, lines):
        self.flicks.append((self.front, lines))
        if self.front or not self.front_only:
            self.top += total

    def capture(self):
        img = np.zeros((50, 50, 3), np.uint8)
        img[:, :] = self.top % 200
        return img


def test_a_program_that_scrolls_only_in_front_is_learned_once(monkeypatch):
    monkeypatch.setattr(app_scroll, "SCROLL_WAYS", {})
    monkeypatch.setattr(app_scroll, "SHOW_WAIT", 0)
    app = App("com.tencent.xinWeChat")
    app.scroll_by("down", 100)
    assert app.flicks == [(False, False), (True, False)] and app.top == 100  # 后台没动，到前台动了
    app.flicks.clear()
    app.scroll_by("down", 100)
    assert app.flicks == [(True, False)] and app.top == 200  # 记住了：直接到前台，不再先在后台白试
    assert app.ops == ["scroll", "scroll"]  # 一下滚动一声


def test_a_program_that_scrolls_in_the_background_never_takes_the_focus(monkeypatch):
    monkeypatch.setattr(app_scroll, "SCROLL_WAYS", {})
    monkeypatch.setattr(app_scroll, "SHOW_WAIT", 0)
    app = App("com.apple.Safari", front_only=False)
    app.scroll_by("down", 100)
    app.scroll_by("down", 100)
    assert app.fronted == 0 and app.flicks == [(False, False), (False, False)]


def test_a_playing_video_is_not_taken_for_scrolling_but_a_real_scroll_is():
    rng = np.random.default_rng(5)
    page = rng.integers(0, 255, (900, 300, 3), dtype=np.uint8)
    before = page[:400].copy()
    playing = before.copy()
    playing[100:220, 40:200] = rng.integers(0, 255, (120, 160, 3), dtype=np.uint8)   # 只有视频那块换了画面
    assert not app_scroll.scrolled_between(before, playing)
    assert app_scroll.scrolled_between(before, page[150:550].copy())


def test_a_picture_only_screen_scrolls_a_screen_at_a_time_and_says_whether_it_moved(monkeypatch):
    monkeypatch.setattr(app_scroll, "SHOW_WAIT", 0)
    app = App("com.tencent.xinWeChat", front_only=False)
    asked = []
    app.from_picture = lambda: True
    app.view_height = lambda ref=None: 500.0
    app.scroll_by = lambda direction, points, ref=None: asked.append(points)
    app._shown_change = lambda *_a: False                          # 画面没动：真到头了
    app.scroll("down")
    assert asked == [400.0] and app.scroll_moved is False


def test_scrolling_to_the_top_of_a_picture_only_screen_swipes_until_it_stops_moving(monkeypatch):
    """微信没有滚动条、不理 Home：一下下快划，连着两下画面都不变才算到头（只有一下像没动的接着划）；没真动过就照实说没动。"""
    monkeypatch.setattr(app_scroll, "SHOW_WAIT", 0)
    app = App("com.tencent.xinWeChat", front_only=False)
    asked, changes = [], iter([True, False, True, False, False])
    app.from_picture = lambda: True
    app.view_height = lambda ref=None: 500.0
    app.scroll_by = lambda direction, points, ref=None: asked.append((direction, points))
    app._shown_change = lambda *_a: next(changes)
    assert app.scroll_edge("up") is True
    assert asked == [("up", 1500.0)] * 5 and app.scroll_moved is True


def test_a_side_list_that_does_not_move_hands_over_to_the_main_pane(monkeypatch):
    """要滚的是聊天，对准的却是会话列表里的名字：那边一下都没动，换到最宽那一栏再滚，不说「到头了」。"""
    monkeypatch.setattr(app_scroll, "SHOW_WAIT", 0)
    app = App("com.example.chat", front_only=False)
    asked, changes = [], iter([False, True, False, False])
    app.from_picture = lambda: True
    app.view_height = lambda ref=None: 500.0
    app.scroll_by = lambda direction, points, ref=None: asked.append(ref)
    app._shown_change = lambda *_a: next(changes)
    app._main_pane = lambda: (300.0, 900.0)
    app.scroll_point = lambda ref=None: (100.0, 200.0)
    assert app.scroll_edge("down", "e3") is True
    assert asked == ["e3", None, None, None] and app.scroll_moved is True
