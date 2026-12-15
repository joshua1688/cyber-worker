"""按时间定读到哪：各家写时间的样子都认得，比要的时间早的就是尽头。"""

from datetime import datetime

from cyber_worker.flow.agent.timebound import cutoff_of, end_marker, time_of

NOW = datetime(2026, 12, 10, 15, 0)  # 周四下午三点


def test_times_written_every_way_are_read():
    assert time_of("14分钟前", NOW) == datetime(2026, 12, 10, 14, 46)
    assert time_of("东莞市·恒圣驾校 2小时前", NOW) == datetime(2026, 12, 10, 13, 0)
    assert time_of("1天前", NOW).day == 9 and time_of("昨天 18:20", NOW).day == 9
    assert time_of("星期二", NOW) == datetime(2026, 12, 8) and time_of("周四", NOW) == datetime(2026, 12, 3)
    assert time_of("12月1日", NOW) == datetime(2026, 12, 1) and time_of("12月25日", NOW).year == 2025
    assert time_of("2026-11-30", NOW) == datetime(2026, 11, 30)
    assert time_of("我三天前说过的那件事其实早就办好了你别担心了啊真的", NOW) is None  # 正文里说的不算


def test_the_end_is_the_first_item_older_than_asked():
    today = end_marker(None, "今天", NOW)
    assert not today.search("16分钟前") and today.search("16小时前") and today.search("1天前")
    three = end_marker(None, "3天", NOW)
    assert not three.search("2天前") and three.search("4天前")
    assert cutoff_of("12月1日以来", NOW) == datetime(2026, 12, 1) and cutoff_of("本周", NOW) == datetime(2026, 12, 7)


def test_a_person_or_a_time_whichever_comes_first():
    import re
    either = end_marker(re.compile("张三"), "今天", NOW)
    assert either.search("张三：早") and either.search("1天前") and not either.search("李四：好")
    assert end_marker(None, "说不清", NOW) is None  # 认不出的时间：不按时间停


def test_the_picture_numbers_written_after_a_post_do_not_hide_its_time():
    older = end_marker(None, "3天", NOW)
    assert older.search("路由器：三兽临阵（4天前）（配图：截图编号 2026-12-10/ab12.png）")
    assert not older.search("张三：早（2小时前）（配图：截图编号 2026-12-10/ab12.png）")
