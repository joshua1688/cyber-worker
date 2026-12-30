"""设备上看过、可没记下位置的一条：自己上下划着找回去；没写读到哪为止的，先读一段就交回来。"""
from __future__ import annotations

from types import SimpleNamespace as NS

from test_keep_scrolling import Phone

from cyber_worker.automation.agent.tools.places import PlaceTools
from cyber_worker.automation.agent.tools.read_scroll import _open_ended


class Runner(PlaceTools):
    def __init__(self) -> None:
        self._places, self.step = {}, NS(failed=False)
        self._begin = lambda *_a: self.step
        self._check = self._touch = lambda: None

    def _quick_settle(self, driver, _seen):
        return dict(driver.elements())


def go(phone, item, viewed):
    rt = Runner()
    return rt._scroll_to_item(NS(), NS(args={"item": item}, think=""), phone, viewed), rt.step.failed


def test_a_line_seen_before_is_found_above_or_below():
    for at in (50, 0):
        phone = Phone(at=at)
        told, failed = go(phone, "第 20 行", ["第 20 行的内容"])
        assert "滚到了「第 20 行的内容」" in told and not failed
        assert phone.at <= 20 < phone.at + 6


def test_a_line_never_seen_is_not_searched_for():
    phone = Phone()
    told, _ = go(phone, "第 20 行", ["别的"])
    assert phone.swipes == 0 and "还没有滚着读过" in told


def test_a_line_that_is_gone_ends_as_a_failure():
    told, failed = go(Phone(lines=20), "已删除", ["已删除的一条"])
    assert failed and "没再看到" in told


def test_only_a_read_without_any_end_is_cut_short():
    assert _open_ended({"direction": "down", "from": "新版特性"}, None)
    assert _open_ended({"since": "最近"}, None)
    for a in ({"since": "3天"}, {"to": "昨天"}, {"from": "今天"}, {"more": True}, {"seconds": 300}):
        assert not _open_ended(a, None), a
    assert not _open_ended({}, 30)


def test_a_reused_number_is_not_taken_for_the_line_and_a_known_distance_is_covered_at_once():
    """编号跟着屏上的位置走（手机列表常这样）：编号还在，字已经是别的了。"""
    from cyber_worker.automation.agent.tools.places import ScreenPlaces

    class Recycled(Phone):
        def elements(self):
            return [(f"r{i - self.at}", t) for i, (_r, t) in enumerate(super().elements(), self.at)]

        def rect(self, ref):
            return (0.0, int(ref[1:]) * 100.0, 300.0, 90.0)

    phone, places = Recycled(at=0), ScreenPlaces(0.0)
    places.add(phone.elements(), phone.rect)
    for _ in range(10):
        phone.scroll_by("down", 400)
        places.add(phone.elements(), phone.rect, 400)
    rt, phone.swipes = Runner(), 0
    rt._keep_places(places.index("菜谱", 600, None))
    told = rt._scroll_to_item(NS(), NS(args={"item": "第 3 行"}, think=""), phone, [])
    assert "滚到了「第 3 行" in told and phone.at <= 3 < phone.at + 6
    assert phone.swipes <= 3
