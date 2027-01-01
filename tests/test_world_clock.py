"""外地时间：时差、夏令时由程序算，不靠模型推。"""
import datetime

from cyber_worker.engine.world_clock import line

NOW = datetime.datetime(2027, 1, 1, 2, 30)


def test_cities_named_with_a_time_get_their_offsets():
    said = line("我在北京，要和伦敦、旧金山的同事开会，1 月 6 号哪个时间合适", NOW)
    assert "1月6日" in said and "伦敦 UTC+0，比北京慢 8 小时" in said and "旧金山 UTC-8，比北京慢 16 小时" in said


def test_summer_time_and_now():
    assert "UTC-7，夏令时，比北京慢 15 小时" in line("7 月 10 日洛杉矶几点开球", NOW)
    assert "现在那边 " in line("东京现在几点", NOW)


def test_places_without_a_time_question_are_left_alone():
    assert line("伦敦有什么好玩的", NOW) == "" and line("明天几点下雨", NOW) == ""


def test_clock_times_in_the_question_are_converted_both_ways():
    """她晚上 11 点睡是北京第二天中午，不让模型口算成半夜。"""
    now = datetime.datetime(2027, 1, 1, 3, 5)
    told = line("给多伦多的表姐打电话，她早上 8 点起床、晚上 11 点睡，我这边几点合适", now)
    assert "多伦多 早上 8:00 = 北京 晚上 21:00" in told and "多伦多 晚上 23:00 = 北京 次日中午 12:00" in told
    assert "北京 早上 8:00 = 多伦多 前一天晚上 19:00" in told
    assert " = " not in line("旧金山和伦敦一起开会，北京晚上 10 点", now)  # 两个城市：各地时差已经够用
