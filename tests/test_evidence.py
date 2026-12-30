"""证据表：模型记的每一条要真在原文里；回答把数安到别家头上要认得出。"""
from cyber_worker.engine import cite, touch_up
from cyber_worker.engine.evidence import Fact, misplaced, noted, read_facts, same

REPORT = ("连续两年位列全国第11名、稳居A++序列的浙江大学医学院附属邵逸夫医院。"
          "浙江大学医学院附属第一医院 排名第6名，床位 12,400 张。")
FULL = "浙江大学医学院附属第一医院"


def sources():
    s = cite.Sources()
    s.add("浙江大学报", "https://www.zju.edu.cn/a", REPORT)
    s.add("成都月子中心排行榜", "https://www.aidigong.com/news", "爱帝宫排名前三，价格 4 万元起步")
    return s


def test_short_and_full_names_of_one_place():
    assert same("浙大一院", FULL) and same(FULL, "浙大一院（庆春院区）")
    assert not same("浙大一院", "浙江大学医学院附属邵逸夫医院") and not same("浙大二院", FULL)


def test_only_facts_that_are_in_the_page_are_kept():
    kept, refused = read_facts([
        {"who": "浙江大学医学院附属邵逸夫医院", "what": "全国第 11 名、A++", "year": "2021", "where": "全国", "from": 1},
        {"who": "浙大一院", "what": "全国第 6 名", "from": 1}, {"who": FULL, "what": "床位 12400 张", "from": 1},
        {"who": FULL, "what": "床位 3000 张", "from": 1}, {"who": "", "what": "没有编号"}, "乱写"], sources())
    assert [f.what for f in kept] == ["全国第 11 名、A++", "床位 12400 张"] and kept[0].year == "2021"
    assert refused == ["[1] 里没有「浙大一院」这个名字", "[1] 里没有 3000"] and read_facts(None, sources()) == ([], [])


def test_a_place_praising_itself_is_pointed_out():
    s = sources()
    said = noted([Fact("爱帝宫", "排名前三", 2), Fact("爱帝宫", "价格 4 万元起步", 2), Fact(FULL, "排名第6名", 1)], [], s)
    assert said.count("它自己说") == 1 and "排名前三" in said and not noted([Fact(FULL, "排名第6名", 1)], [], s)


FACTS = [Fact("浙江大学医学院附属邵逸夫医院", "全国第 11 名、A++", 1), Fact(FULL, "全国第 6 名，床位 12400 张", 1)]


def test_a_figure_given_to_another_place_is_found():
    assert "邵逸夫" in misplaced("全国第 11 名、A++ 序列[1]", "浙大一院", (1,), FACTS)
    assert not misplaced("全国第 11 名、A++ 序列[1]", "邵逸夫医院", (1,), FACTS)
    assert not misplaced("床位 12400 张[1]", "浙大一院", (1,), FACTS)
    assert not misplaced("第 11 名[2]", "浙大一院", (2,), FACTS)  # 标的是别的来源
    assert not misplaced("第 11 名[1]", "", (1,), FACTS) and not misplaced("一共 11 项", "浙大一院", (1,), [])


def test_a_figure_for_a_whole_region_or_group_is_not_misplaced():
    facts = [Fact("全国", "计发月数 117 个月", 1), Fact("灵活就业人员", "缴费 24%", 1)]
    assert not misplaced("计发月数 117 个月[1]", "你的情况", (1,), facts)
    assert not misplaced("缴费 24%[1]", "你的情况", (1,), facts)


def test_the_wrong_owner_is_repaired_or_noted():
    answer = f"### 3. 浙大一院（{FULL}）\n\n- 连续两年全国第 11 名[1]。\n- 床位 12400 张[1]。"
    got = touch_up.repair(None, answer, sources(), facts=FACTS)
    assert got.noted == 1 and "全国第 11 名」来源里讲的是「浙江大学医学院附属邵逸夫医院」" in got.answer
