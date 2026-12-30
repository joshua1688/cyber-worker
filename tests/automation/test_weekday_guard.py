"""回答里的日期和星期对着日历核对。"""
from datetime import date

import pytest

from cyber_worker.automation.agent.guards.weekday import put_weekdays_right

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
