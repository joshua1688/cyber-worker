"""一列带评分的：程序排前几名，同分的一起说；回答漏了同分的补一句。"""
from cyber_worker.engine import score_rank

ROWS = ["甲片 站点评分 9.9 33万人评 主演：某某", "乙片：上部 站点评分 9.6 3万人评", "丙片 站点评分 9.6 24万人评",
        "丁 演唱会 站点评分 9.6 2万人评", "戊片｜9.5分｜6万人评", "己片 站点评分 9.1", "庚片 暂无评分", "站点评分 9.9 2万人评",
        "戊片 9.5分 己片 9.1分"]
ASK = "正在上映的里评分最高的三部，各讲什么"


def test_names_and_scores_are_read_row_by_row():
    # 没名字的、两条粘在一起的不要
    got = score_rank.scores(ROWS)
    assert got == {"甲片": 9.9, "乙片：上部": 9.6, "丙片": 9.6, "丁 演唱会": 9.6, "戊片": 9.5, "己片": 9.1}


def test_the_model_is_told_the_top_with_ties_together():
    said = score_rank.digest(ROWS, ASK)
    assert "9.9 分：甲片；9.6 分：乙片：上部、丙片、丁 演唱会（并列）" in said and "己片" not in said
    assert not score_rank.digest(ROWS, "最便宜的三部") and not score_rank.digest(ROWS[:3], ASK)


def test_a_tie_for_the_last_place_that_was_left_out_is_added():
    answer = "1. 甲片，9.9分\n2. 乙片：上部，9.6分\n3. 丙片，9.6分"
    assert score_rank.left_ties(answer, ROWS, ASK) == "「丁 演唱会」也是 9.6 分，和上面 9.6 分的并列。"
    assert not score_rank.left_ties(answer + "\n丁演唱会也是 9.6 分，并列", ROWS, ASK)
    assert score_rank.left_ties(answer + "\n乙片和丙片并列", ROWS, ASK)  # 只说了列出的两个并列，还是漏了一个
    assert list(score_rank.leaders(ROWS, ASK)) == ["甲片", "乙片：上部", "丙片", "丁 演唱会"]
    assert not score_rank.left_ties("1. 甲片，9.9分", ROWS, "评分最高的一部")
