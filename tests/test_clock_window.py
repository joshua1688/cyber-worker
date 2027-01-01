"""要找的是一天里的哪一段，和按它挑网页段落。"""
from cyber_worker.engine import clock_window, passages


def test_the_part_of_the_day_asked_for():
    for want, span in (("早上6点到9点出发的高铁", (360, 540)), ("下午2点到5点半的场次", (840, 1050)), ("9点前到上海", (360, 540)),
                       ("19:30以后开场", (1170, 1350)), ("晚上的航班", (1080, 1440)), ("上午10点到下午3点", (600, 900))):
        assert clock_window.window(want) == span, want
    for want in ("二等座多少钱", "早上去晚上回", "买 3 点心", "9 点到 6 点"):
        assert clock_window.window(want) is None, want


def test_rows_in_the_asked_hours_are_picked_from_a_long_timetable():
    rows = [f"G{7000 + i} | 杭州东 {h:02d}:{m:02d} | 上海虹桥 {h + 1:02d}:{m:02d} | 二等座 73 元"
            for i, (h, m) in enumerate((h, m) for h in range(5, 22) for m in range(0, 60, 5))]
    got, _ = passages.pick("\n".join(rows), "杭州东到上海虹桥晚上7点到8点出发的高铁、二等座票价", 1500)
    assert sum(r in got for r in rows if "杭州东 19:" in r) >= 8
    morning, _ = passages.pick("\n".join(rows), "杭州东到上海虹桥 9点前出发的高铁", 1500)
    assert "杭州东 07:" in morning and "杭州东 19:" not in morning
