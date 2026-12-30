"""放假日历：照官方通知的原文算哪天休、请几天能连休几天，回答算错的挑得出来。"""
from datetime import date

from cyber_worker.engine import days_off

NOTICE = """国务院办公厅关于2027年部分节假日安排的通知
现将2027年元旦、春节放假调休日期的具体安排通知如下。
一、元旦：1月1日（周五）至3日（周日）放假，共3天。
二、春节：2月5日（农历除夕、周五）至13日（农历正月初八、周六）放假调休，共9天。1月31日（周日）、2月14日（周日）上班。
三、端午节：6月9日（周三）放假1天。
四、国庆节：10月1日（周五）至7日（周四）放假调休，共7天。9月26日（周日）、10月9日（周六）上班。
"""
HOLIDAYS = days_off.read(NOTICE)
TODAY = date(2026, 12, 25)


def best(name, n):
    h = next(x for x in HOLIDAYS if x.name == name)
    return days_off.Calendar(HOLIDAYS).breaks(h, n)


def test_the_notice_is_read_as_written():
    assert [(h.name, h.days) for h in HOLIDAYS] == [("元旦", 3), ("春节", 9), ("端午节", 1), ("国庆节", 7)]
    assert HOLIDAYS[1].workdays == (date(2027, 1, 31), date(2027, 2, 14))
    assert days_off.read("春节：2月5日至13日放假") == []  # 没写哪一年的不猜


def test_a_holiday_over_the_new_year_and_names_not_known_beforehand():
    got = days_off.read("关于2028年部分节假日安排的通知\n一、开海节：2027年12月31日（周五）至1月2日（周日）放假，共3天。")
    assert [(h.name, h.start, h.end) for h in got] == [("开海节", date(2027, 12, 31), date(2028, 1, 2))]


def test_leave_never_counts_a_working_day_or_a_make_up_day_as_rest():
    assert [b.days for b in best("端午节", 2)] == [5, 5]  # 周六到周三，或者周三到周日
    assert best("春节", 4)[0].start == date(2027, 2, 1) and best("春节", 4)[0].days == 13  # 1 月 31 日补班，到此为止
    assert best("国庆节", 1)[0].days == 8


def test_the_table_skips_what_is_over_and_says_which_days_to_ask_for():
    said = days_off.table(HOLIDAYS, date(2027, 3, 1))
    assert "春节" not in said and "请 2 天（6月10日（周四）、6月11日（周五））：6月9日（周三）至6月13日（周日）连休 5 天" in said
    assert days_off.table(HOLIDAYS, date(2028, 1, 1)) == ""


def test_wrong_sums_are_found_and_right_ones_pass():
    bad = "## 春节\n- 请3天，连休13天\n## 端午节\n请 2 天 → 连休 6 天\n## 国庆节\n- 连休：10月1日–10月10日"
    found = days_off.wrong(bad, HOLIDAYS)
    assert len(found) == 3 and "10月9日（周六）要补班" in found[2]
    assert days_off.wrong(days_off.table(HOLIDAYS, TODAY), HOLIDAYS) == []
    assert days_off.wrong("国庆请 1 天连休 8 天", HOLIDAYS) == [] == days_off.wrong(bad, [])


def test_the_dates_must_hold_with_the_leave_asked_for():
    said = "### 端午节 · 请 2 天 → 连休 5 天\n- 连休：6月8日–12日（周二到周六），**5天**"
    assert "只请 2 天休不到" in days_off.wrong(said, HOLIDAYS)[0]
    assert days_off.wrong("### 端午节 · 请 2 天\n- 连休：6月9日–13日，5 天\n- 再多请 1 天：连休6月8日–13日", HOLIDAYS) == []
    assert "是 3 天，不是 5 天" in days_off.wrong("端午节：连休5天（6月7日–6月9日）", HOLIDAYS)[0]
