"""问今天的数：手上只有前几天的就打开实时页面看一眼。"""
from datetime import date

import pytest

from cyber_worker.engine import cite, todays

TODAY = date(2026, 12, 30)


def _sources(*days):
    s = cite.Sources()
    for i, day in enumerate(days):
        s.add(f"页面{i}", f"https://a{i}.example.com/x", "字", day)
    return s


@pytest.mark.parametrize("said", ["今天的美元汇率是多少", "现在金价多少一克", "实时大盘怎么样，指数多少"])
def test_old_numbers_are_sent_back_once_with_the_live_pages(said):
    s = _sources(date(2026, 12, 17), None)
    why, note = todays.flaw(said, "约 0.0414[1]，换算见[2]。", s, [], TODAY)
    assert "12 月 17 日" in why and "https://a1.example.com/x" in why and "12 月 17 日" in note
    assert todays.flaw(said, "约 0.0414[1]，换算见[2]。", s, ["看网页 https://a1.example.com/x：…"], TODAY) is None


@pytest.mark.parametrize(("said", "days"), [
    ("今天的美元汇率是多少", (date(2026, 12, 29),)), ("今天的美元汇率是多少", (date(2026, 12, 1), date(2026, 12, 30))),
    ("今天的美元汇率是多少", (None,)),
    ("今天我升职了，帮我写条朋友圈", (date(2026, 12, 1),)), ("上个月汇率多少", (date(2026, 11, 20),)),
    ("挑三款现在能买到的，写型号、价格、宽度", (date(2026, 11, 20),))])
def test_fresh_unknown_or_not_asked(said, days):
    marked = "".join(f"[{i + 1}]" for i in range(len(days)))
    assert todays.flaw(said, f"数{marked}", _sources(*days), [], TODAY) is None


def test_any_changing_figure_asked_for_today_counts():
    old, said = _sources(date(2026, 12, 20)), "1 万美元今天换成人民币能换多少"
    assert todays.flaw(said, "数[1]", old, [], TODAY) is None  # 不是会变的事
    old.items[0].volatile = True
    assert todays.flaw(said, "数[1]", old, [], TODAY)
    assert todays.flaw("从今天算还有多少天放假", "数[1]", old, [], TODAY) is None
