"""手机上动完手：控件连着几次一样就算停了，写着加载中的接着等。"""
from __future__ import annotations

from types import SimpleNamespace as NS

from cyber_worker.automation.agent.tools import pulse


def reads(*screens):
    left = list(screens)
    seen: list = []

    def pulse_once():
        now = left.pop(0) if len(left) > 1 else left[0]
        seen.append(now)
        return now

    return NS(pulse=pulse_once), seen


def page(*labels):
    return tuple((x, (0, 0, 1, 1)) for x in labels)


def test_it_stops_once_the_controls_stay_the_same():
    driver, seen = reads(page("首页"), page("详情"), page("详情"))
    assert pulse.steady(driver, lambda _s: None, lambda: False)
    assert len(seen) == 4 and seen[-1] == page("详情")


def test_a_page_that_says_loading_is_waited_for():
    driver, seen = reads(page("加载中..."), page("加载中..."), page("加载中..."), page("加载中..."), page("三条结果"))
    assert pulse.steady(driver, lambda _s: None, lambda: False)
    assert seen[-1] == page("三条结果")


def test_windows_without_controls_use_the_other_way():
    assert not pulse.steady(NS(), lambda _s: None, lambda: False)
    assert not pulse.steady(NS(pulse=lambda: None), lambda _s: None, lambda: False)


def test_a_loading_line_under_a_full_list_is_not_waited_for():
    full = page(*(f"第 {i} 条视频的标题写得挺长的" for i in range(12)), "加载中...")
    driver, seen = reads(full)
    assert pulse.steady(driver, lambda _s: None, lambda: False)
    assert len(seen) == 3


def test_a_page_not_drawn_yet_is_read_again_only_when_the_last_one_could_be_read():
    driver, seen = reads(None, None, page("详情"))
    driver.by_controls = True
    assert pulse.steady(driver, lambda _s: None, lambda: False) and seen[-1] == page("详情")
    driver, seen = reads(None, None, page("详情"))
    assert not pulse.steady(driver, lambda _s: None, lambda: False) and len(seen) == 1
