"""按范围归档、算之前列条件：换一种东西（志愿、体检、价格）走的是同一套。"""
from types import SimpleNamespace as NS

import pytest

from cyber_worker.automation.agent.guards.finish import content_problems
from cyber_worker.engine import bands
from cyber_worker.engine.cite import Sources
from cyber_worker.engine.givens import checked, unknown

RANKS = [{"name": "冲", "from": "37500", "to": "47500"}, {"name": "稳", "from": 47500, "to": 55000},
         {"name": "保", "from": "5.5万", "to": 80000}]
SCHOOLS = [{"name": "甲大学 计算机", "value": "42,210"}, {"name": "乙大学 软件", "value": "5.06万"},
           {"name": "丙大学 通信", "value": 61126}, {"name": "丁大学", "value": 10409}]


def done(items, ranges):
    return ["搜索「x」：3 条", f"{bands.HEAD}：\n{bands.sort(items, ranges)}"]


def test_each_one_goes_where_its_number_falls():
    got = bands.sort(SCHOOLS, RANKS).splitlines()
    assert got[0].startswith("冲（37500 到 47500）：甲大学") and "乙大学" in got[1] and "丙大学" in got[2]
    assert got[3] == "哪档都不在的：丁大学 = 10409"
    assert "一样都没有" in bands.sort(SCHOOLS[:1], RANKS)
    assert [p.band for p in bands.placed(done(SCHOOLS, RANKS))] == ["冲", "稳", "保"]


def test_a_wrong_place_in_the_answer_is_sent_back():
    answer = ("## 冲（37500–47500）\n\n**1. 甲大学**\n- 2025 年位次 **42210**\n**2. 丙大学**\n- 位次 61126\n\n"
              "## 稳\n### 乙大学\n- 位次 5.06 万\n\n## 要想清楚的\n- 丙大学位次 61126，学费贵\n")
    told, user = bands.flaw(answer, done(SCHOOLS, RANKS))
    assert "丙大学 通信（61126）写在了「冲」，程序归的是「保」" in told and "甲大学" not in told and "乙大学" not in told
    assert "应该算「保」" in user
    assert bands.flaw(answer.replace("- 位次 61126\n", ""), done(SCHOOLS, RANKS)) is None and bands.flaw(answer, []) is None


def test_small_numbers_and_tables_need_the_name_too():
    ranges = [{"name": "偏低", "to": 3.8}, {"name": "正常", "from": 3.9, "to": 6.1}, {"name": "偏高", "from": 6.2}]
    kept = done([{"name": "空腹血糖", "value": "7.2 mmol/L"}, {"name": "血钾", "value": "4.1"}], ranges)
    table = "| 项目 | 数 | 结论 |\n|---|---|---|\n| 空腹血糖 | 7.2 | 正常 |\n| 血钾 | 4.1 | 正常 |\n| 别的 | 7.2 | 正常 |"
    assert [(p.name, here) for p, here in bands.wrong(table, kept)] == [("空腹血糖", "正常")]


def test_a_range_written_backwards_is_refused():
    with pytest.raises(ValueError, match="from 写小的"):
        bands.sort(SCHOOLS, [{"name": "冲", "from": 47500, "to": 37500}, {"name": "稳", "from": 1}])
    with pytest.raises(ValueError, match="至少两档"):
        bands.sort(SCHOOLS, [])


def test_the_way_to_sort_is_told_only_when_asked_to():
    assert "先找一张列得全的总表" in bands.hint("按冲、稳、保各挑 3 所") and bands.hint("把这些耳机按价格分三档")
    assert not bands.hint("查查附近公办和民办各要多少钱") and not bands.hint("分析一下这份档案")


def test_every_given_is_looked_up_where_it_is_said_to_come_from():
    sources = Sources()
    sources.add("某市社保", "https://a.example/1", "计发基数 9,112 元，灵活就业缴费比例 20%，其中 8% 进个人账户")
    known, lines = checked([{"name": "计发基数", "value": "9112", "from": "[1]"},
                            {"name": "缴费比例", "value": "0.2", "from": "1"},
                            {"name": "已交", "value": "12", "from": "用户说的"}, {"name": "涨幅", "value": "3%", "from": "估的"},
                            {"name": "最低基数", "value": "4552", "from": "[1]"}], "交了 12 年", sources)
    assert known == {"计发基数": "9112", "缴费比例": "0.2", "已交": "12", "涨幅": "3%"}
    assert "[1] 里没有这个数，没用它算" in lines[4] and lines[3].endswith("（估的）")


def test_numbers_out_of_nowhere_are_named():
    assert unknown(["9112*0.6*21", "364*12/158"], ["计发基数 9112，按 60% 交", "一共 21 年"]) == ["364", "158"]


def test_a_daily_budget_counts_every_day():
    from cyber_worker.engine.voice.budget import confess, hint, over_budget
    days = "【Day 1】\n- 花费：45 元\n【Day 2】\n- 花费：38 元\n【Day 3】\n- 蛋白质约 110g｜花费：47 元\n一周总花费约 130 元"
    assert "47 元，要减 7 元" in over_budget("排 7 天增肌餐：男，175，62 公斤，一天 40 块", days)
    assert not over_budget("一天 40 块", days.replace("45", "39").replace("47", "40"))
    assert over_budget("一天预算 40", "总花费约 317 元，日均 45 元，略超 40 元预算")
    assert "36 元左右" in hint("排 7 天增肌餐，一天 40 块") and not hint("一天 40 块") and not hint("我每天跑 5 公里")
    said = confess("一天 40 块", days)
    assert "Day 1、Day 3比你说的多了 5–7 元" in said and not confess("一天 40 块", days + "\n有两天超了预算")


def test_nothing_goes_into_a_range_without_its_number():
    ask = "按冲、稳、保各挑 2 所，说清往年多少位次能上"
    answer = ("### 🔴 冲（有希望）\n\n**1. 甲大学（某市）**\n- 往年位次：2024 年外省 592 分；**本省具体数据未查到**\n"
              "**2. 乙大学**\n- 位次 42210\n- 毕业去向没查到\n\n### 稳\n**3. 丙大学**\n- 学校最低 599 分，专业精确位次没查到\n"
              "这一档只找到 1 所，另一所没查到数据\n\n### 没查到，没法分档\n**4. 丁大学**\n- 位次没查到\n")
    assert bands.ungrounded(ask, answer, []) == ["甲大学"]
    told, user = bands.groundless(ask, answer, [])
    assert "甲大学" in told and "没法分档" in told and "不作数" in user
    table = "| 档 | 学校 | 位次 |\n|---|---|---|\n| 稳 | 戊大学 | 未查到 |\n| 保 | 己大学 | 61126 |"
    assert bands.ungrounded(ask, table, []) == ["戊大学"]
    assert not bands.ungrounded("推荐两所学校", answer, [])
    assert bands.groundless(ask, answer.replace("未查到", "61126"), []) is None


def test_money_with_conditions_says_whether_they_are_met():
    from cyber_worker.engine.voice import entitlement
    ask = "估一估退休后每个月能领多少养老金：交了 12 年，按最低基数交的"
    assert "条件" in entitlement.hint(ask)
    assert "够不够条件" in entitlement.flaw(ask, "按最低基数交，每月约 1198 元")[0]
    assert entitlement.flaw(ask, "现在还领不了：最少要交满 15 年，你差 3 年。补上以后每月约 1500 元") is None
    assert entitlement.flaw(ask, "没查到计发基数，算不了") is None
    run = NS(text="出差发票在文件夹里，看看 12 月能报多少", sources=NS(items=[]))
    assert not content_problems(run, "能报 1181.10 元", ["读了「发票1.txt」"])
    assert not content_problems(run, "能报 1181.10 元", ["看了图片「IMG_2201.jpg」：出租车发票"])  # 拍的照也是他自己的单据
    assert content_problems(run, "能报 1181.10 元", ["算：1"])
    assert not entitlement.hint("买房贷 120 万，等额本息，每个月还多少") and not entitlement.hint("今天晚饭能吃多少")
