"""说好在手机应用里看，中途改成上网查：回答后面照实说；三部同分的漏了一部也补上。"""
from live_fakes import agent_runner, wait_end
from test_whole_list import D, _Films

from cyber_worker.automation.agent import other_ways

ASK = "在手机上打开影讯，看看评分最高的三部各讲什么"
OPENED = "打开「影讯」（整个画面换了）"
SEARCHED = "搜索「甲片 剧情」「乙片 剧情」：8 条结果（只有摘要）"


def test_only_a_real_change_of_way_is_told():
    said = other_ways.told(ASK, "甲片讲开店", [OPENED, SEARCHED])
    assert said == "上面有一部分是上网查的，不是在「影讯」里看的。"
    assert "没有在你说的那台设备上看" in other_ways.told(ASK, "甲片讲开店", ["借手机 失败：没接上", SEARCHED])
    assert not other_ways.told(ASK, "甲片讲开店", [OPENED])
    assert not other_ways.told(ASK, "甲片讲开店", [OPENED, "搜索「甲片」 失败：没网"])
    assert not other_ways.told(ASK, "网上说甲片讲开店", [OPENED, SEARCHED])  # 自己说过了
    assert not other_ways.told(ASK + "，剧情上网查", "甲片讲开店", [OPENED, SEARCHED])
    assert not other_ways.told("甲片讲什么", "甲片讲开店", [SEARCHED])


def test_in_a_whole_task_the_answer_names_the_tie_and_the_list_says_search_once():
    phone = _Films()
    phone.rows[3] = "影片03 评分 9.7 5万人评"  # 和第三名同分
    answer = "1. 影片00，9.9分\n2. 影片01，9.8分\n3. 影片02，9.7分"
    r, _, _, asked = agent_runner([D("create_workflow", {"name": "x", "app": "影讯", "inputs": {}}),
                                   D("scroll", {"direction": "down"}), D("finish", {"result": answer})], phone)
    r.start(ASK)
    st = wait_end(r, 20)
    assert st["status"] == "done" and "「影片03」也是 9.7 分" in st["note"], st["note"]
    said = next(x for x in asked[-1]["done"] if "程序按评分排好了" in x)
    assert "9.7 分：影片02、影片03（并列）" in said


def test_searching_one_of_the_leaders_searches_the_others_too():
    """淘票票真出过：提醒一次搜完没用，三部还是一部部搜，中间各想二十来秒。"""
    from types import SimpleNamespace

    from cyber_worker.automation.agent import ranked_rows
    rows = {"甲片：上部": "甲片：上部 评分 9.9 主演：张三,李四", "乙片！": "乙片！ 评分 9.6", "丙片": "丙片 评分 9.6 剧情片第一"}
    run = SimpleNamespace(text=ASK, feed=[], leaders=dict(rows))
    assert ranked_rows.searches(run, ["丙片 电影 剧情"], 6) == ["丙片 电影 剧情", "甲片：上部 电影 剧情", "乙片！ 电影 剧情"]
    assert ranked_rows.searches(run, ["甲片 上部 剧情"], 6) == ["甲片 上部 剧情"]  # 只带一次
    run.leaders = dict(rows)
    assert ranked_rows.searches(run, ["甲片 上部 剧情 张三"], 6)[1:] == ["乙片！ 剧情", "丙片 剧情"]  # 它的主演不带给别的
    run.leaders = dict(rows)
    assert ranked_rows.searches(run, ["甲片 上部 剧情"], 2) == ["甲片 上部 剧情", "乙片！ 剧情"]
    run.leaders = {"甲片": "", "乙片": ""}
    assert ranked_rows.searches(run, ["今天天气"], 6) == ["今天天气"] and ranked_rows.searches(run, ["甲片"], 6) == ["甲片"]
