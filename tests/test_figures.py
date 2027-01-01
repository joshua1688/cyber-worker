"""数字交给程序算：隔多久先算好，算式重算一遍，另起的一件事不带前面的数字。"""
from datetime import date

import pytest

from cyber_worker.engine.voice.deliverable import flaws
from cyber_worker.engine.voice.figures import (
    misread_clocks,
    spans,
    stands_alone,
    strays,
    wants_sums,
    wrong_sums,
    wrong_total,
)


@pytest.mark.parametrize(("text", "told"), [
    ("说好六点来接我，七点半才到", "六点（6:00）和七点半（7:30）隔 1 小时 30 分钟（90 分钟）"),
    ("约了 14:20，他 15:05 才来", "14:20（14:20）和15:05（15:05）隔 45 分钟"),
    ("昨晚十点二十才到，说好的是八点四十五", "昨晚十点二十（22:20）和八点四十五（8:45）隔 1 小时 35 分钟（95 分钟）"),
    ("晚上十一点睡，七点起", "晚上十一点（23:00）和七点（7:00）隔 8 小时（480 分钟）"),
    ("九点上班，下午六点下班", "九点（9:00）和下午六点（18:00）隔 9 小时（540 分钟）"),
    ("12月24日出发，1月3日回来", "12月24日到1月3日相差 10 天")])
def test_how_long_between_two_times_is_worked_out_first(text, told):
    assert spans(text, date(2026, 12, 24)) == [told]


@pytest.mark.parametrize("text", ["快一点，早一点弄完", "给我提三点建议，再说两点理由", "这一点我不同意", "六点来接我",
                                  "涨了 3 点 5%", "有点累", "六点一个人到", "上午10点40的车，我九点一刻出门"])
def test_words_that_are_not_two_times_in_order(text):
    assert not spans(text)


def test_a_time_copied_wrong_is_sent_back():
    text = "说好六点来接我，七点半才到"
    assert "7:30" in misread_clocks(text, "约好 18:00，他 18:30 才到")
    assert not misread_clocks(text, "约好 18:00，他 19:30 才到，22:00 才吃上饭") and not misread_clocks(text, "他迟到了")


def test_the_total_of_a_list_is_added_up():
    plan = "1. 热身 3分钟\n2. 深蹲 10 分钟\n3. 平板支撑 1分钟×2组\n"
    assert "15 分钟" in wrong_total(plan + "合计正好30分钟")
    assert not wrong_total(plan + "合计15分钟") and not wrong_total(plan + "照着做")


def test_sums_are_worked_out_again():
    fine = [{"calc": "120+80*2", "is": 280}, {"calc": "1000/3", "is": "333元"}, {"calc": "x+1", "is": 2}, "乱写"]
    assert wrong_sums(fine) == []
    assert wrong_sums([{"calc": "45×2+60", "is": 140}]) == ["45*2+60 应该是 150，不是 140"]
    assert "应该是 150" in flaws("两个人门票 45，车 60，一共多少", "一共 140", [{"calc": "45*2+60", "is": 140}])
    assert wants_sums("两个人，门票45块") and not wants_sums("在干嘛")


BEFORE = ["国庆两天行程，预算 500", "住 280，吃 220，一共 500"]


def test_figures_from_another_matter_are_sent_back():
    text = "帮我写一份搞笑的检讨书，我昨天把室友的泡面吃了还不承认，他气得一晚上没理我"
    assert strays(text, "罚请客一顿，500 以内", BEFORE) == ["500"]
    assert not strays(text, "罚请客一顿，300 以内", BEFORE)


@pytest.mark.parametrize("text", ["刚才那份行程里住宿能不能再便宜一点，吃的可以多花一些没关系", "一共多少",
                                  "那把这两集给我下载下来吧，你应该知道去哪个资源站去下的吧"])
def test_going_on_with_the_same_matter_keeps_its_figures(text):
    assert not stands_alone(text) and not strays(text, "一共 500", BEFORE)


def test_a_clock_written_another_way_is_the_same_time():
    from cyber_worker.engine.voice.figures import same_clock
    assert same_clock("7:30", "周六晚上 7:30 和 8:30 各一场", "每周六 19:30、20:30 开演")
    assert same_clock("8:30", "周六晚上 7:30 和 8:30 各一场", "晚上七点半、晚上八点半")
    assert not same_clock("7:00", "7:00 开门", "17:00 开门") and not same_clock("7:00", "7:00 开门", "19:00 关门")


def test_a_total_the_rows_add_up_to_was_worked_out():
    from cyber_worker.engine.voice.figures import added_up
    table = "| 午饭 | 120–150 |\n| 晚饭 | 80–100 |\n| 车费 | 40–50 |\n| **合计** | **240–300** |"
    assert added_up(table) == {"240", "300"}
    assert added_up("- 机票 860\n- 酒店 2 晚 640\n- 合计 1500") == {"1500"}
    assert added_up(table.replace("240–300", "400–500")) == set() and added_up("一共 27 条") == set()


def test_lines_that_say_they_are_estimates():
    from cyber_worker.engine.voice.figures import estimated
    plan = "门票 45 元\n**花费（估的）**\n午饭 60\n打车 80\n\n一共走 12 公里"
    assert estimated(plan) == "**花费（估的）**\n午饭 60\n打车 80"
    assert estimated("- 油费我估个 150\n- 停车 20") == "- 油费我估个 150"
    assert estimated("低估了，其实有 300 人") == "" and estimated("大概 300 人") == ""


@pytest.mark.parametrize("text", [
    "帮我挑幼儿园：上网查附近的公办和民办各要多少钱、几月报名，每条写出处，"
    "再给我一张参观清单（写城市、孩子几岁）：某某区，孩子 3 岁，预算 2500",
    "上网查查本地看牙的行情：这个项目公立和私立各要多少钱，最划算的排前面：种一颗后槽牙"])
def test_an_errand_that_says_everything_itself_is_a_new_one(text):
    assert stands_alone(text)


@pytest.mark.parametrize("text", [
    "把行程压到一天以内，晚上八点前回酒店，午饭也别去那么远的地方吃，找附近的，顺便把第二顿换成面馆，人均控制在四十块以内就行",
    "再找几家便宜一点的，最好离地铁近，走路十分钟以内能到，晚上能停车的那种，价格都列出来给我看看，差评多的不要，要能带孩子去的",
    "（引用助手说的：「查到了，那句台词在第 107 集」）去资源站那里下载一下，下完告诉我",
    "这个项目要多少钱，公立和私立差在哪里，帮我都查清楚"])
def test_long_words_may_still_point_back(text):
    assert not stands_alone(text)


def test_a_total_of_the_amount_column_is_not_an_unread_number():
    from cyber_worker.engine.voice.figures import column_total
    said = "1. **耳机**：4030.18 元（10 笔）\n2. **跑鞋**：3403.36 元（9 笔）\n3. **键盘**：2645.21 元（6 笔）\n\n" \
           "三样加起来 10078.75 元"
    assert column_total(said, ["10078.75"]) == {"10078.75"}
    assert column_total(said, ["10079.75", "7433.54"]) == set()  # 差一点的、只加了两行的不算


HOUSES = "| 月租 | 4200 | 4400 |\n| 面积 | 58㎡ | 66㎡ |\n| 通勤 | 25 分钟 | 38 分钟 |\n落选的：C 没电梯，E 月租 5200 超了 700"


def test_numbers_never_shown_are_caught_in_a_follow_up():
    from cyber_worker.engine.voice.figures import UNSEEN_MIN, unseen
    made = unseen("没有电梯也行，不超过 6 楼呢", "C 小区月租 4300、62㎡，比 A 贵 100", HOUSES)
    assert "4300" in made and "62" in made and len(made) >= UNSEEN_MIN
    assert unseen("那 D 呢", "D 月租 4400，比 A 贵 200，大 8 平，合每平 66.7", HOUSES) == []
    assert unseen("一公里等于多少英里，跑一个马拉松大概要消耗多少热量", "42.195 公里约 2800 大卡", HOUSES) == []
    # 随便两个数一减凑得出来的不算有依据（5200 − 1400、58 − 13）
    assert set(unseen("没有电梯也行呢", "C 小区也进来了：3800 块、4 楼、45 分钟通勤", HOUSES)) == {"3800", "45"}
