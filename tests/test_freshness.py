"""来源的发布日期，和把旧数写成现在的。"""
from datetime import date, timedelta

from cyber_worker.engine import freshness, touch_up
from cyber_worker.engine.cite import Sources

TODAY = date(2026, 12, 25)


def test_the_date_comes_from_metadata_url_or_the_head_and_never_the_future():
    assert freshness.from_html('<meta property="article:published_time" content="2026-09-08T10:00">', TODAY) == date(2026, 9, 8)
    assert freshness.from_html('{"datePublished": "2025-01-02"}', TODAY) == date(2025, 1, 2)
    assert freshness.published("https://a.cn/2026/09/08/x.html", "", TODAY) == date(2026, 9, 8)
    assert freshness.published("https://a.cn/x", "作者 2026年3月5日 发布", TODAY) == date(2026, 3, 5)
    assert freshness.published("https://a.cn/x", "3天前 · 正文", TODAY) == date(2026, 12, 22)
    assert freshness.published("https://a.cn/x", "2027-01-01 上映", TODAY) is None
    intro = ("某某动画是某公司出品的作品，讲少年走出大墟的故事，2024年10月27日在某网站播出，"
             "每周日更新一集，全剧共二十六集，后来又续订了年番，至今还在更新。")
    assert freshness.published("https://a.cn/x", intro, TODAY) is None  # 文章讲到的日子不是发布日
    assert freshness.published("https://a.cn/x", "2024-10-27 开播", TODAY) is None
    assert freshness.published("https://a.cn/x", "字" * 600 + "2020-01-01", TODAY) is None


def test_old_sources_say_so():
    assert "约 4 个月前" in freshness.told(date(2026, 9, 8), TODAY) or "约 3 个月前" in freshness.told(date(2026, 9, 8), TODAY)
    assert freshness.told(date(2026, 12, 20), TODAY) == "发布于 2026-12-20" and freshness.told(None, TODAY) == ""


def test_an_old_figure_called_current_is_marked_with_its_date():
    old = date.today() - timedelta(days=100)
    s = Sources()
    s.add("旧文", "https://a.cn/1", "目前更新到第98集", old)
    s.add("新页", "https://a.cn/2", "目前更新到第114集", date.today())
    got = touch_up.repair(None, "目前更新到第98集[1]。", s).answer
    assert f"{old.year} 年 {old.month} 月" in got and "没查到出处" not in got
    for fine in ("目前更新到第114集[2]。", f"截至{old.month}月更新到第98集[1]。"):
        assert touch_up.repair(None, fine, s).answer == fine


def test_the_date_in_an_address_with_a_letter_beside_it_is_read():
    today = date(2026, 12, 31)
    assert freshness.published("https://a.gov.cn/jg/202309/t20230927_4687720.htm", "", today) == date(2023, 9, 27)
    assert freshness.published("https://news.example.com/rain/a/20260804A04F8800", "", today) == date(2026, 8, 4)
    assert freshness.published("https://a.example.com/item/202309271234567", "", today) is None
