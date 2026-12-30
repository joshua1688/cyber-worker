"""视频在原网站上的信息：只认网页写给搜索引擎看的标准元数据，没写就没有。"""
import json

from cyber_worker.automation.media import page_origin, page_title


def test_schema_org_video():
    ld = {"@context": "https://schema.org", "@graph": [{"@type": "WebPage"}, {
        "@type": "VideoObject", "author": {"@type": "Person", "name": "张三"}, "uploadDate": "2026-05-01T08:00:00+08:00",
        "interactionStatistic": [{"interactionType": {"@type": "WatchAction"}, "userInteractionCount": "12,345"},
                                 {"interactionType": "https://schema.org/LikeAction", "userInteractionCount": 67}]}]}
    html = f'<head><script type="application/ld+json">{json.dumps(ld)}</script></head>'
    assert page_origin.of_html(html) == {"author": "张三", "published": "2026-05-01T08:00:00", "plays": 12345, "likes": 67}


def test_meta_tags_and_numbers_written_in_the_description():
    html = ('<meta name="author" content="周末徒步"><meta itemprop="uploadDate" content="2026-06-02 10:20:30">'
            '<meta name="description" content="徒步记录, 视频播放量 1.2万、弹幕量 3、点赞数 456、评论数：7">')
    assert page_origin.of_html(html) == {"author": "周末徒步", "published": "2026-06-02T10:20:30", "plays": 12000,
                                         "likes": 456, "comments": 7}


def test_nothing_is_guessed():
    html = ('<meta property="og:site_name" content="某视频网"><meta name="author" content="某视频网">'
            '<meta name="description" content="这条视频播放破 100 万"><script type="application/ld+json">{坏的</script>')
    assert page_origin.of_html(html) == {} and page_origin.of_html("") == {}
    assert page_origin.of_row({"title": "x", "metas": None, "ld": "x"}) == {}


def test_the_background_page_brings_it_with_the_title(monkeypatch):
    monkeypatch.setattr(page_title.headless, "run", lambda *a, **k: (r for r in [
        {"title": "徒步", "og": "徒步", "metas": {"author": "张三"}, "ld": []}]))
    assert page_title.look("https://example.com/v") == ("徒步", {"author": "张三"})
