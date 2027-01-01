"""排日子：话里说到星期几就给日历；照错的星期推出来的日子要重新排。"""
import datetime

from cyber_worker.engine import today
from cyber_worker.engine.weekday import wrong_dates, wrong_days

NOW = datetime.datetime(2026, 12, 31, 6, 0)


def test_the_months_that_were_said_get_a_calendar():
    got = today.calendar("1 月里最早哪天全家都行？弟只有周日有空", NOW)
    assert "2027年1月" in got and "周日 3、10、17、24、31" in got and got.count("年") == 1
    assert today.calendar("帮我看看今天的新闻", NOW) == ""
    assert "2026年12月" in today.calendar("这周五有空吗", NOW) and "2027年1月" in today.calendar("这周五有空吗", NOW)
    assert "2027年2月" in today.calendar("2 月 16 号是周几？哪天合适", NOW)


def test_a_wrong_weekday_is_pointed_out():
    day = NOW.date()
    assert wrong_days("最早是 2月1日（周日）", today=day) == ["「2月1日（周日」其实是星期一"]
    assert wrong_days("最早是 1月17日（周日）", today=day) == []


def test_a_wrong_year_and_a_day_worked_out_from_it_are_pointed_out():
    day = NOW.date()
    assert wrong_days("会议日期：2026年1月4日（周一）", today=day) == [
        "「2026年1月4日（周一」对不上：2026 年这天是星期日，2027 年这天才是周一"]
    assert wrong_days("会议日期：2027年1月4日（周一）", today=day) == []
    assert wrong_dates("老陈下周三（1/7）前发群里", today=day) == ["「周三（1/7）」对不上：这天是星期四"]
    assert wrong_dates("老陈下周三（1月13日）前发群里", today=day) == []
    assert wrong_dates("下周三（1/7）", "通知：周三（1/7）交", today=day) == []  # 原文就这么写的


def test_a_year_said_about_something_else_does_not_move_the_nearest_date():
    day = datetime.date(2026, 12, 31)
    said = "依据是 2026 年 9 月确认仍在执行的目录。元旦后第一个周末是 1月2日（周六）和 1月3日（周日）"
    assert wrong_days(said, today=day) == []
    assert wrong_days("元旦后第一个周末是 1月2日（周日）", today=day) == ["「1月2日（周日」其实是星期六"]


def test_days_the_user_named_are_worked_out():
    thursday = datetime.datetime(2026, 12, 31, 19, 20)
    assert "下周末 = 1月9日（周六）、1月10日（周日）" in today.said_days("下周末两天去黄山", thursday)
    got = today.said_days("明晚出发，下下周六回，这周五先订票", thursday)
    assert "明晚 = 1月1日（周五）" in got and "下下周六 = 1月16日（周六）" in got and "这周五 = 1月1日（周五）" in got
    assert today.said_days("每个周末都去", thursday) == ""


def test_a_date_across_the_new_year_gets_its_year():
    thursday = datetime.datetime(2026, 12, 31, 19, 20)
    assert "1 月 5 号 = 2027年1月5日（周二）" in today.said_days("1 月 5 号到 6 号请事假", thursday)
    for said in ("12 月 20 号去出差了", "2026 年 1 月 5 日的发票", "2026年1月5日的发票", "7月1日入职"):
        assert today.said_days(said, thursday) == "", said
    assert "12月30日 = 2026年12月30日" in today.said_days("12月30日的流水", datetime.datetime(2027, 1, 2, 9, 0))


def test_how_long_since_a_month_is_worked_out():
    now = datetime.datetime(2026, 12, 31, 19, 20)
    assert "2021年7月到今天 = 5 年 5 个月" in today.said_days("2021.7–现在 某公司 运营专员", now)
    assert "1977年5月到今天 = 49 年 7 个月" in today.said_days("我妈 1977 年 5 月生的", now)
    assert "2018年9月到今天 = 8 年 3 个月" in today.said_days("我 2018 年 9 月开始上班", now)
    assert "到今天 = 1 年" in today.said_days("2025年12月入职", now)
    for said in ("2027 年 1 月 1 日起租一年", "2024 年 3 月的账单", "版本 2021.75 开始支持"):
        assert "到今天" not in today.said_days(said, now), said


def test_days_in_a_dated_note_count_from_the_day_it_was_written():
    from cyber_worker.engine.today import written_days
    now = datetime.date(2027, 1, 1)
    told = written_days("12 月 30 日例会\n图标周四给，周五前要，下周二上线，1 月 8 日（周五）复查", now)
    assert "周四 = 12月31日" in told and "周五 = 1月1日" in told and "下周二 = 1月5日" in told
    assert not written_days("例会\n图标周四给", now)  # 没写是哪天的
    assert not written_days("1 月 10 日活动通知\n周六上午集合", now)  # 将来的日子：是活动那天，不是写的那天
    assert not written_days("2027-01-01 记录\n周四给", now)  # 就是今天写的，照平常算
