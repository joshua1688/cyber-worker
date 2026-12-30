"""引的第几条：查到的内容里要有这部法规的这一条。"""
import pytest

from cyber_worker.engine.voice.article_numbers import cited, flaw, number, unproved

PAGE = "《某某管理条例》全文 第一条 为了规范管理，制定本条例。 第二十二条 经营者应当退还余款。"


@pytest.mark.parametrize(("text", "n"), [("563", 563), ("五百六十三", 563), ("十六", 16), ("二十", 20), ("一百零二", 102)])
def test_chinese_and_arabic_numerals_are_the_same_number(text, n):
    assert number(text) == n


def test_an_article_missing_from_every_source_is_sent_back():
    answer = "依据《某某管理条例》第 16 条，应当退款。\n**某某管理条例**第二十二条也写了。"
    assert cited(answer) == [("某某管理条例", 16), ("某某管理条例", 22)]
    assert unproved(answer, [PAGE]) == [("某某管理条例", 16)]
    got = flaw(answer, [PAGE])
    assert got and "第 16 条" in got[0] and "22" not in got[0]


def test_the_article_must_come_from_the_same_law():
    assert unproved("《另一部办法》第 22 条", [PAGE]) == [("另一部办法", 22)]
    assert flaw("《某某管理条例》（2024 年 7 月 1 日起施行）第 22 条", [PAGE]) is None


def test_lists_and_news_are_not_articles():
    assert cited("榜单第 3 条热搜很有意思。\n《某某日报》报道，第 5 条评论最热") == []
    assert flaw("第 16 条说要退款", [PAGE]) is None  # 没写是哪部法规：不猜


def test_a_short_name_is_only_held_to_the_article_number():
    assert unproved("消法第 22 条、司法解释第 9 条", [PAGE]) == [("司法解释", 9)]
