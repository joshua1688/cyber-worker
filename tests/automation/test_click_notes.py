"""点了没反应、新内容在画面外：说得出原因（agent/click_notes）。"""
from types import SimpleNamespace as NS

from cyber_worker.automation.agent import click_notes
from cyber_worker.automation.agent.common import flipped
from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.io.mac.app_changes import ChangesMixin


def test_a_grey_control_says_so_and_tells_when_it_wakes_up(monkeypatch):
    monkeypatch.setattr(ax, "attr", lambda element, name: element.get(name))
    grey = "09:00" + ax.grey_mark({"AXEnabled": False}, "AXButton")
    assert click_notes.unmoved(grey) == click_notes.GREY and not click_notes.unmoved("09:00")
    assert not ax.grey_mark({"AXEnabled": True}, "AXButton") and not ax.grey_mark({}, "AXButton")
    assert not ax.grey_mark({"AXEnabled": False}, "AXStaticText")
    assert flipped(["提交" + ax.GREYED], ["提交"]) == ["提交 现在能按了"]


def test_new_content_below_the_screen_is_pointed_out():
    def page(tall, bottom_at):
        return NS(_tall=800.0, _page_box=lambda: (0, bottom_at - tall, 900, tall), page_frame=lambda: (0, 100, 900, 700))

    grew = ChangesMixin.grew_below
    assert grew(page(1100, 1200)) and not grew(page(810, 1200)) and not grew(page(1100, 800))
    assert click_notes.grown(NS(grew_below=lambda: True)) == click_notes.BELOW and not click_notes.grown(NS())


def test_a_click_that_only_recolours_or_changes_words_off_screen_did_work():
    off = NS(news=lambda: ("已选 6排6座，共 ¥45",), spot_changed=lambda r: False)
    assert "已选 6排6座" in click_notes.quiet_change(off, (0, 0, 9, 9))
    blue = NS(news=tuple, spot_changed=lambda r: True)
    assert "别再点" in click_notes.quiet_change(blue, (0, 0, 9, 9)) and not click_notes.quiet_change(blue, None)
    assert not click_notes.quiet_change(NS(news=tuple, spot_changed=lambda r: False), (0, 0, 9, 9))


def test_the_words_that_appeared_anywhere_in_the_window_are_kept():
    a = NS(_heard_anything=lambda: False, _mark=0, _feed=NS(seq=0), _region=None, _news=())
    assert ChangesMixin._changed(a, ["还没选座", "确认"], lambda: ["已选 6排6座", "确认"]) and a._news == ("已选 6排6座",)
