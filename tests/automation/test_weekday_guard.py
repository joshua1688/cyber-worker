"""回答里的日期和星期对着日历核对。"""
from datetime import date

import pytest

from cyber_worker.engine.weekday import add_mismatch_note, put_weekdays_right, wrong_days

TODAY = date(2026, 12, 17)  # 星期四


@pytest.mark.parametrize("said,right", [
    ("1. 12/11（周四）15:12：你发了一张图片\n2. 12/12（周五）20:56",
     "1. 12/11（周五）15:12：你发了一张图片\n2. 12/12（周六）20:56"),
    ("12月11日（星期五）和 12/13 周日", "12月11日（星期五）和 12/13 周日"),
    ("2026年12月13日 星期天", "2026年12月13日 星期天"),
    ("1月1日（周五）放假", "1月1日（周五）放假"),  # 离今天最近的是明年元旦
    ("昨天 12:23 发的，版本 13/40 周五更新", "昨天 12:23 发的，版本 13/40 周五更新"),
])
def test_weekdays_follow_the_calendar(said, right):
    assert put_weekdays_right(said, today=TODAY) == right


def test_a_weekday_the_page_itself_writes_is_kept():
    assert put_weekdays_right("12/11（周四）", "通知 12/11（周四）停电", TODAY) == "12/11（周四）"


def test_the_year_the_answer_is_about_decides_the_weekday():
    """讲的是明年的安排、日期没写年份：按明年算，不能按离今天近的今年改。"""
    today = date(2026, 12, 25)
    said = "2027年安排（2026年11月5日发文）\n## 2027年拼假表\n- 请 10月8日（周四），9月13日（周一）"
    assert put_weekdays_right(said, today=today).endswith("请 10月8日（周五），9月13日（周一）")
    assert put_weekdays_right("2019年定的规矩。12月11日（周五）", today=today).endswith("12月11日（周五）")


def test_most_of_the_dates_tell_which_year_it_is():
    today = date(2026, 12, 25)
    said = ("2027年拼假表（2026年11月发布）\n**国庆节**\n10月1日（周五）、10月9日（周六）、9月26日（周日）、10月7日（周三）")
    assert put_weekdays_right(said, today=today).endswith("10月7日（周四）")


def test_next_years_days_are_not_judged_by_the_year_the_notice_came_out():
    """去年年底发的通知讲明年的事：文中只写了发布那天的年份，1 月、2 月是下一年的。"""
    now = date(2026, 12, 31)
    right = "2026年11月5日发的通知：1月31日（周日）上班"
    assert not wrong_days(right, "", now)
    said = "2026年11月5日发的\n- 1月31日（周日）\n- 2月1日周一\n- 2月4日周四\n- 2月14日周六补班"
    assert wrong_days(said, "", now) == ["「2月14日周六」其实是星期日"]
    assert not wrong_days("2026年3月5日出事，3月6日（周五）查清", "", now)


def test_a_mismatch_in_the_users_own_file_is_kept_and_told():
    own, now = "读了「活动安排.md」\n时间：1 月 16 日（周五）下午 2 点", date(2027, 1, 1)
    answer = "时间：1月16日（周五）下午2点"
    assert put_weekdays_right(answer, own, now) == answer  # 空格写法不一样也认得出是照抄的
    assert "2027 年 1 月 16 日是周六，原来写的是周五" in add_mismatch_note(answer, own, now)
    assert add_mismatch_note(answer, own + "\n2026 年活动", date(2028, 1, 1)) == answer  # 往年的文件
    assert add_mismatch_note("12月28日（周一）", "12 月 28 日周一", now) == "12月28日（周一）"  # 几天前的算去年
    assert add_mismatch_note("1月16日（周六）", own, now) == "1月16日（周六）"
