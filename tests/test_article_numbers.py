"""引的第几条：查到的内容里要有这部法规的这一条。"""
import pytest

from cyber_worker.engine.voice.article_numbers import cited, flaw, number, unproved, unsourced_laws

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


def test_a_law_named_from_memory_is_pointed_out():
    text = "依据《环境噪声污染防治法》和《中华人民共和国民法典》处理，《小王子》不算"
    assert unsourced_laws(text, "") == ["环境噪声污染防治法", "中华人民共和国民法典"]
    assert unsourced_laws(text, "民法典第一千条") == ["环境噪声污染防治法"]


def test_words_before_a_law_without_title_marks_are_not_its_name():
    read = ["《中华人民共和国民法典》第七百一十条：承租人按照约定的方法使用租赁物……"]
    for lead in ("但", "我查过", "依据", ""):
        assert unproved(f"{lead}民法典第 710 条是全国适用的", read) == []
    assert unproved("我查过民法典第 711 条", read) == [("民法典", 711)]
    assert unproved("劳动合同法实施条例第 710 条", read) == [("劳动合同法实施条例", 710)]
