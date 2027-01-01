import pytest

from cyber_worker.engine import cite

PAGE = "香山公园开放时间。自 11 月 1 日起，市属公园执行冬季开放时间，香山公园 6:30 开园，17:00 停止入园，18:00 闭园。门票 10 元。"


def sources():
    s = cite.Sources()
    s.add("香山公园 · 开放时间", "https://www.xiangshanpark.com.cn/hours",
          "旺季 6:00 开园，18:30 停止入园。门票 10 元，60 周岁以上免票。")
    s.add("北京市公园管理中心", "https://gygl.beijing.gov.cn/n", PAGE)
    return s


def test_same_address_keeps_its_number_and_takes_the_longer_text():
    s = cite.Sources()
    assert s.add("A", "https://a.com/1", "摘要") == 1
    assert s.add("B", "https://b.com", "x") == 2
    assert s.add("A 全文", "https://a.com/1", "读到的全文更长") == 1 and s.get(1).text == "读到的全文更长"
    assert s.get(3) is None and s.get(1).site == "a.com"


def test_markers_are_stripped_and_belong_to_their_sentence():
    answer = "旺季 6:00 开门[1]。11 月起 6:30 开门、17:00 停止入园。[2]门票 10 元【1】"
    assert cite.strip(answer) == "旺季 6:00 开门。11 月起 6:30 开门、17:00 停止入园。门票 10 元"
    assert [n for _, n in cite.claims(answer)] == [(1,), (2,), (1,)]


def test_an_answer_without_any_source_is_sent_back():
    s = sources()
    assert "出处编号" in cite.uncited("冬季 6:30 开门，17:00 停止入园。", s)  # 查过网却没标
    assert not cite.uncited("这个没查到。", s) and not cite.uncited("冬季 6:30 开门[2]。", s)
    assert not cite.uncited("随便说说", cite.Sources())  # 没查过网：不管


def test_figures_are_looked_up_in_the_cited_source():
    s = sources()
    assert cite.missing_figures("冬季 7:00 开门", (2,), s) == ["7:00"]
    assert cite.missing_figures("冬季 6:30 开门、17:00 停止入园", (2,), s) == []
    assert cite.missing_figures("27 岁，6:30 开门", (2,), s) == ["27"]
    assert cite.missing_figures("27 岁，6:30 开门", (2,), s, said="我 27 岁") == []  # 用户自己说的数不用出处


def test_the_same_amount_written_another_way_is_found():
    s = cite.Sources()
    s.add("种牙", "https://a.example/1", "从1万5降到6千，服务费 45000 元")
    assert cite.missing_figures("从 1.5 万降下来，服务费 4.5 万", (1,), s) == []
    assert cite.missing_figures("服务费 15000 元", (1,), s) == []
    assert cite.missing_figures("从 2.5 万降下来", (1,), s) == ["2.5"]


def test_a_place_that_is_recommended_needs_a_source():
    bare = "挂耳鼻喉科[1]。\n\n## 去哪家\n\n- 市第一人民医院\n- 省中医院\n\n都是强项。"
    assert cite.unmarked_places(bare) == ["市第一人民医院", "省中医院"]
    assert not cite.unmarked_places("## 去哪家\n\n排名都查过[1]：\n\n- 市第一人民医院\n- 省中医院")  # 同一节标过
    assert not cite.unmarked_places("去三甲医院就行，别去小诊所。") and not cite.unmarked_places("省中医院远吗", said="省中医院")


def test_a_made_up_rank_is_found():
    s = cite.Sources()
    s.add("骨科", "https://a.example/1", "骨科 国家临床重点专科")
    assert cite.unbacked_ranks("市一医院骨科是省内前三[1]。", s)
    assert cite.unbacked_ranks("市一医院是国家临床重点专科[1]。第一天先休息，前三步照做。", s) == []
    assert cite.unbacked_ranks("没查到市一医院排第几，但市第一人民医院等三家是省内公认最强的。", s)


def test_cites_list_the_sources_the_answer_used():
    got = cite.cites("冬季 6:30 开门、17:00 停止入园[2]。门票 10 元，60 岁以上免票[1]。", sources())
    assert [c["n"] for c in got] == [1, 2] and got[1]["site"] == "gygl.beijing.gov.cn"
    assert got[1]["url"] == "https://gygl.beijing.gov.cn/n" and set(got[0]) == {"n", "title", "url", "site"}


def test_a_relative_year_follows_the_year_the_source_writes():
    from datetime import date
    today = date(2026, 12, 24)
    s = cite.Sources()
    s.add("免票公告", "https://a.example/1", "2025年12月1日起取消门票")
    s.add("运动会", "https://b.example/2", "首届 2024-05-03 开幕，第二届 2026-05-03 开幕")
    s.add("新馆", "https://c.example/3", "2026/3/8 开馆")
    fix = lambda text: cite.put_year_right(text, s, today)  # noqa: E731
    assert fix("今年12月1号起免票[1]。") == "2025年12月1号起免票[1]。"
    assert fix("去年 12 月 1 日起免票[1]。") == "去年 12 月 1 日起免票[1]。"
    assert fix("今年5月3日开幕[2]。") == "今年5月3日开幕[2]。"  # 来源里有两个年份：分不清，不动
    assert fix("今年3月8日开馆[3]。") == "今年3月8日开馆[3]。"
    assert fix("今年12月1号我去过。") == "今年12月1号我去过。"  # 没标来源


LIST_PAGE = ("今日热榜\n某地四名副局长退休后领薪一百二十万\n"
             "三位航天员返回后首次公开亮相\n芯片管制走向立法\n上一页 下一页 登录 注册")
STORY = ("据当地纪委通报，四名副局长退休以后仍由原单位按月发放工资，几年里累计领取一百二十万元。"
         "通报说，这笔钱已经全部退回，相关负责人被立案调查。")


def test_an_account_built_on_headlines_is_sent_back():
    """要讲清楚经过：标的来源只有标题的那几条挑出来；读过正文的、照实说只看到标题的不算。"""
    s = cite.Sources()
    s.add("今日热榜", "https://a.example/hot", LIST_PAGE)
    s.add("通报", "https://b.example/1", STORY)
    ask = "挑两条热点，讲清楚是怎么回事"
    thin = cite.headlines_only(ask, "1. 四名副局长退休后仍按月领工资，累计一百二十万[1]。\n"
                               "2. 航天员首次公开亮相，状态不错[1]。", s)
    assert len(thin) == 2 and thin[1].startswith("航天员")
    good = "1. 四名副局长退休后仍由原单位按月发工资，钱已退回[1][2]。\n2. 航天员首次公开亮相，只看到标题[1]。"
    assert cite.headlines_only(ask, good, s) == []
    # 正文讲的是另一件事，不能替这一条作证
    assert cite.headlines_only(ask, "航天员落地后第一次公开露面[2]。", s)
    # 没要讲经过的（列榜单、查价格、查天气）不管
    assert cite.headlines_only("看看今天的热搜榜前十", "第一条是副局长退休后领薪[1]。", s) == []


def test_only_a_request_for_the_story_needs_the_story():
    for ask in ("挑两条热点，讲清楚是怎么回事", "这件事说清楚一点", "把经过讲明白"):
        assert cite.EXPLAIN.search(ask), ask
    for ask in ("还没公布的说明白，别自己猜", "把怎么算的用大白话讲清楚", "每个说清寓意"):
        assert not cite.EXPLAIN.search(ask), ask


def test_what_the_user_is_told_to_fill_in_is_not_a_request_for_the_story():
    s = cite.Sources()
    s.add("退费规定", "https://a.cn/1", "退费规定")
    answer = "市场监管部门七日内受理、三十日内给调解结果[1]。"
    assert cite.headlines_only("讲清楚是怎么回事", answer, s)
    assert cite.headlines_only("商家不给退钱，帮我想办法（写买了什么、怎么回事）：健身卡", answer, s) == []


def test_a_line_that_ends_in_marks_only_names_the_source():
    s = cite.Sources()
    s.add("养老金计发办法", "https://a.cn/1", "字")
    assert cite.strip(cite.name_sources("- 公式：[1]\n- 基数 8537 元[1]", s)) == "- 公式：养老金计发办法\n- 基数 8537 元"


def test_a_table_cell_with_only_marks_gets_the_source_name():
    s = cite.Sources()
    s.add("养老金计发办法", "https://a.gov.cn/1", "基数 8433 元")
    table = "| 项目 | 数 | 出处 |\n|---|---|---|\n| 基数 | 8433 元 | [1] |\n| 指数 | 1.07[1] | 算的 |"
    got = cite.strip(cite.name_sources(table, s))
    assert "| 8433 元 | 养老金计发办法 |" in got and "| 1.07 | 算的 |" in got


def test_a_mark_used_as_a_name_becomes_the_name():
    s = cite.Sources()
    s.add("计发月数百科", "https://a.com/1", "x")
    s.add("科普文", "https://b.com/2", "y")
    def shown(text):
        return cite.strip(cite.name_sources(text, s))
    assert shown("按 [1] 的公式推算") == "按「计发月数百科」 的公式推算"
    assert shown("再叠一层接着按[1]。别松手") == "再叠一层接着按。别松手"
    assert shown("用干净的布使劲按[1]\n") == "用干净的布使劲按\n"
    assert shown("持续按[1]，别松手") == "持续按，别松手"
    assert shown("（国发 38 号， [2] 里也列了）") == "（国发 38 号，「科普文」 里也列了）"
    assert shown("按梯次收（[1] 只说梯次）") == "按梯次收（「计发月数百科」 只说梯次）"
    assert shown("查到数据 [1]，很常见[2]") == "查到数据，很常见"
    assert shown("他拿不出任何依据[1]。") == "他拿不出任何依据。" and shown("没有法律依据[1]") == "没有法律依据"
    assert shown("基数 8433 元 [1]，涨了 [2]。") == "基数 8433 元，涨了。"


def test_a_rounded_result_counts_as_worked_out():
    s = sources()
    assert cite.missing_figures("大约 2,700 元", (1,), s, said="2686.78 2687") == []
    assert cite.missing_figures("大约 2,900 元", (1,), s, said="2687") == ["2,900"]
    assert cite.missing_figures("第 20 天", (1,), s, said="21") == ["20"]

def test_a_page_title_with_site_names_in_it_does_not_break_the_table():
    s = cite.Sources()
    s.add("门票多少钱一张？|风景区|某省_某某网", "https://a.cn/1", "门票 150 元")
    got = cite.strip(cite.name_sources("| 项目 | 价 | 备注 |\n|---|---|---|\n| 门票 | 150 | [1] |", s))
    assert got.endswith("| 门票 | 150 | 门票多少钱一张？ |")


@pytest.mark.parametrize(("said", "there", "ok"), [
    ("宽 79.2cm", "宽度 792mm", True), ("宽 79.2 厘米", "尺寸 1830×792×600", True), ("宽 79.2cm", "宽度 833mm", False),
    ("重 1.5kg", "重量 1500g", True), ("重 1.5kg", "长 1500mm", False)])
def test_the_same_size_in_another_unit_is_backed(said, there, ok):
    s = cite.Sources()
    s.add("参数", "https://a.example.com/1", there)
    assert (cite.missing_figures(said, (1,), s) == []) is ok


def test_a_page_of_headlines_asks_for_the_stories_right_away():
    ask, board = "挑 5 条热搜，讲清楚是怎么回事", "\n".join(f"{i} 某地发生第 {i} 件事 热" for i in range(1, 12))
    assert "备着" in cite.titles_note(ask, board)
    assert cite.titles_note(ask, f"{board}\n{STORY}") == ""  # 有正文
    assert cite.titles_note("看看热搜榜前十", board) == ""  # 只要标题
