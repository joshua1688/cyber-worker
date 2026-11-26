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


def test_problems_send_the_answer_back():
    s = sources()
    assert "出处编号" in cite.problem("冬季 6:30 开门，17:00 停止入园。", s)  # 查过网却没标
    assert cite.problem("这个没查到。", s) == ""
    assert "[5]" in cite.problem("冬季 6:30 开门[5]。", s)
    assert "7:00" in cite.problem("冬季 7:00 开门[2]。", s)  # 数在标的来源里没有
    assert cite.problem("冬季 6:30 开门、17:00 停止入园[2]。门票 10 元[1]。", s) == ""
    assert cite.problem("随便说说", cite.Sources()) == ""  # 没查过网：不管


def test_cites_list_the_sources_the_answer_used():
    got = cite.cites("冬季 6:30 开门、17:00 停止入园[2]。门票 10 元，60 岁以上免票[1]。", sources())
    assert [c["n"] for c in got] == [1, 2] and got[1]["site"] == "gygl.beijing.gov.cn"
    assert got[1]["url"] == "https://gygl.beijing.gov.cn/n" and set(got[0]) == {"n", "title", "url", "site"}
