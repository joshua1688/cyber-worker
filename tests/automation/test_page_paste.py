"""替用户贴截图：用户在动键盘鼠标也贴；页面、占位那一行有一样对不上就不按键。"""
import pytest

from cyber_worker.automation import page_paste as pp
from cyber_worker.automation.executor import Executor

HOLD = "⏳ 正在上传"
T = pp.Target("https://example.com/new", HOLD, "### 截图", ("想看日落", "打不开"))
BODY = f"想看日落\n打不开\n### 截图\n{HOLD}"


class Clock:
    now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, sec):
        self.now += sec


class Form:
    """假网页。resets：前几次贴上后，页面又把框恢复成原样；away：这几段时间用户在别处；misses：前几次粘贴没反应；slips：前几次没选对。"""

    def __init__(self, clock, *, away=(), misses=0, slips=0, uploads=True, resets=0, body=BODY):
        self.clock, self.away, self.misses, self.slips, self.uploads, self.body = clock, away, misses, slips, uploads, body
        self.resets = resets
        self.mark, self.board, self.pasted, self.at = 7, b"shot", [], None

    def clipboard(self):
        return self.mark

    def picture(self):
        return self.board

    def lend(self, picture):
        old, self.board = self.board, picture
        return lambda: setattr(self, "board", old)

    def text(self, target):
        if any(a <= self.clock() < b for a, b in self.away):
            return None
        if self.at is not None and self.resets and self.clock() - self.at > 0.6:
            self.resets, self.at = self.resets - 1, None
        if self.at is not None and self.uploads and self.clock() - self.at > 2:
            return self.body.replace(HOLD, "图")
        return self.body if self.at is None else self.body.replace(HOLD, "Uploading")

    def paste_over(self, target):
        if self.slips:
            self.slips -= 1
            return False
        self.pasted.append(self.board)
        if self.misses:
            self.misses -= 1
        else:
            self.at = self.clock()
        return True


def go(form, mark=7, activity=None):
    ex = Executor(activity)
    try:
        return pp.paste_picture(form, ex, T, mark, clock=form.clock, sleep=form.clock.sleep)
    finally:
        ex.shutdown()


class AlwaysMoving:
    def seconds_since_user_input(self):
        return 0.0


def test_pastes_while_the_user_keeps_moving_the_mouse():
    form = Form(Clock())
    assert go(form, activity=AlwaysMoving()) == pp.DONE and form.pasted == [b"shot"]


def test_waits_for_the_user_to_come_back_to_the_page():
    form = Form(Clock(), away=[(0, 50), (50.5, 80)])
    assert go(form) == pp.DONE and form.at > 80


def test_tries_again_when_the_page_did_not_take_it_or_the_line_was_not_selected():
    form = Form(Clock(), misses=1, slips=2)
    assert go(form) == pp.DONE and len(form.pasted) == 2


def test_pastes_again_when_the_page_puts_the_old_text_back():
    form = Form(Clock(), resets=1)
    assert go(form) == pp.DONE and len(form.pasted) == 2
    form = Form(Clock(), resets=pp.TRIES)
    assert go(form) == pp.FAILED  # 图没留住，不说贴好了


def test_borrows_the_clipboard_when_the_user_copied_something_else():
    form = Form(Clock(), away=[(0, 5)])
    sleep = form.clock.sleep

    def copying(sec):
        sleep(sec)
        if form.mark == 7:
            form.mark, form.board = None, b"their words"
    form.clock.sleep = copying
    assert go(form) == pp.DONE and form.pasted == [b"shot"] and form.board == b"their words"


@pytest.mark.parametrize(("change", "mark", "why"), [
    ({"away": [(0, 999)]}, 7, pp.NO_PAGE),
    ({}, 6, pp.CHANGED),
    ({"body": "别的一份\n### 截图\n" + HOLD}, 7, pp.NO_PAGE),  # 浏览器里开着的以前那份
    ({"body": BODY.replace(HOLD, "")}, 7, pp.REMOVED)])
def test_nothing_is_pasted_when_it_is_not_the_right_place(change, mark, why):
    form = Form(Clock(), **change)
    assert go(form, mark) == why and form.pasted == []


@pytest.mark.parametrize(("change", "times"), [({"misses": 9}, pp.TRIES), ({"uploads": False}, 1)])
def test_a_paste_that_never_works_is_reported(change, times):
    form = Form(Clock(), **change)
    assert go(form) == pp.FAILED and len(form.pasted) == times
