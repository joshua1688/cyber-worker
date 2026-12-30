"""按时间定读到哪：各家写时间的样子都认得，比要的时间早的就是尽头。"""

from datetime import datetime

from cyber_worker.automation.agent.timebound import as_asked, cutoff_of, day_notes, end_marker, time_of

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


def test_recent_days_are_calendar_days_and_always_the_same_stretch():
    assert cutoff_of("7天", NOW) == datetime(2026, 12, 4) == cutoff_of("最近一周", NOW)  # 今天和前 6 天
    task = "把那个聊天最近七天的消息列出来"
    for wrote in ("7天", "7天前", "12月3日", "2026-12-04", "12月4日"):  # 模型怎么换算，都按用户的原话
        assert cutoff_of(as_asked(wrote, task, NOW), NOW) == datetime(2026, 12, 4), wrote
    assert as_asked("本周", "这一周有什么消息", NOW) == "本周" and as_asked("昨天", task, NOW) == "昨天"
    assert as_asked("7天前", "看看7天前他说了什么", NOW) == "7天前" and as_asked("", task, NOW) == ""


def test_days_said_earlier_are_counted_from_the_day_they_were_said():
    """昨天说的「明天」就是今天；「周五」「下周三」也按说话那天算；今天说的不用换。"""
    now = datetime(2026, 12, 24, 3, 24)  # 星期四
    chat = ["前天 19:00", "老周 | 明天交日报", "昨天 14:03", "张经理 | 明天下午 3 点评审会，所有人都要来",
            "张经理 | 客户那边改到周五上午要", "陈老师 | 下周三集合", "今天 09:01", "李 | 明天放假"]
    note = day_notes(chat, now)
    assert "明天下午 3 点评审会" in note and "明天 = 12月24日 星期四，就是今天" in note, note
    assert "明天 = 12月23日 星期三，已经过了" in note
    assert "周五 = 12月25日 星期五，就是明天" in note and "下周三 = 12月30日 星期三" in note
    assert "放假" not in note
    assert day_notes(chat[-2:], now) == "" and day_notes(["随便", "两行"], now) == ""
