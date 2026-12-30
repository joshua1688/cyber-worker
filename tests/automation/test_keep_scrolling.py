"""手机上接连往同一边划：后面几屏程序接着划，路上的字记下来。"""
from __future__ import annotations

import queue
import threading
from types import SimpleNamespace as NS

from cyber_worker.automation.agent import keep_scrolling


class Phone:
    """一页长内容，一屏露 6 行；每行一个编号。"""

    def __init__(self, lines: int = 60, at: int = 6, page: object = None) -> None:
        self.lines, self.at, self.page, self.swipes = lines, at, page, 0

    def touch(self) -> bool:
        return True

    def page_shown(self, _way):
        return self.page

    def view_height(self, _ref=None) -> float:
        return 600.0

    def app_name(self) -> str:
        return "菜谱"

    def elements(self):
        return [(f"e{i}", f"第 {i} 行的内容") for i in range(self.at, min(self.lines, self.at + 6))]

    def rect(self, ref):
        return (0.0, (int(ref[1:]) - self.at) * 100.0, 300.0, 90.0)

    def scroll_by(self, way, points):
        self.swipes += 1
        far = round(points / 100) * (1 if way == "down" else -1)
        self.at = max(0, min(self.lines - 6, self.at + far))


def play(phone: Phone, names=("往上划", "往上划"), text="看看要哪些材料", args=None, last="滚动 down（手指往上划）", rec=None):
    kept: list = []
    rt = NS(_sleep=lambda _s: None, _cancel=threading.Event(), _check=lambda: None, _inbox=queue.Queue(),
            _touch=lambda: None, _keep_places=kept.append)
    run = NS(text=text, steps=[NS(name=n, failed=False) for n in names])
    done, viewed = [last], {}
    keep_scrolling.go_on(rt, run, NS(tool="scroll", args=args or {"direction": "down"}), phone, done, viewed, rec)
    return done[-1], viewed, kept


def test_the_second_swipe_the_same_way_reads_on_without_missing_a_line():
    phone = Phone()
    line, viewed, kept = play(phone)
    assert "接着划了" in line and phone.swipes == keep_scrolling.SCREENS
    seen = sorted(int(t.split()[1]) for t in viewed)
    assert seen == list(range(6, seen[-1] + 1))
    assert kept[0].find("第 12 行")


def test_it_stops_at_the_end_and_says_so():
    line, viewed, _ = play(Phone(lines=14))
    assert "到头了" in line and "第 13 行的内容" in viewed


def test_a_first_swipe_a_video_a_counted_swipe_and_a_jump_are_left_alone():
    for kw in ({"names": ("点「搜索」", "往上划")}, {"text": "往下划三下"}, {"text": "刷 20 个视频"},
               {"args": {"direction": "down", "edge": True}}, {"last": "滚动 down 失败：没动"}):
        phone = Phone()
        play(phone, **kw)
        assert phone.swipes == 0, kw
    phone = Phone(page=object())
    play(phone)
    assert phone.swipes == 0


def test_every_extra_screen_is_kept_in_the_workflow_being_recorded():
    from cyber_worker.automation.agent.recording import Recorded
    rec = NS(steps=[Recorded("往上划", None)])
    phone = Phone()
    play(phone, rec=rec)
    assert len(rec.steps) == 1 + phone.swipes


def test_swiping_back_over_lines_already_read_goes_on_and_tells_how_to_reach_the_top():
    phone = Phone(lines=200, at=150)
    seen = {f"第 {i} 行的内容": None for i in range(200)}
    rt = NS(_sleep=lambda _s: None, _cancel=threading.Event(), _check=lambda: None, _inbox=queue.Queue(),
            _touch=lambda: None, _keep_places=lambda _i: None)
    done = ["滚动 up（手指往下划）"]
    run = NS(text="看看要哪些材料", steps=[NS(name="往下划", failed=False)] * 2)
    keep_scrolling.go_on(rt, run, NS(tool="scroll", args={"direction": "up"}), phone, done, seen)
    assert phone.swipes == keep_scrolling.SCREENS and "edge: true" in done[-1]


def test_one_call_that_asks_for_many_screens_gets_them():
    phone = Phone(lines=400)
    line, _, _ = play(phone, names=("往上划",), args={"direction": "down", "amount": 45})
    assert phone.swipes == 8 and "接着划了 8 屏" in line
    phone = Phone()
    play(phone, names=("往上划",), args={"direction": "down", "amount": 5})
    assert phone.swipes == 0                                   # 只要一屏
