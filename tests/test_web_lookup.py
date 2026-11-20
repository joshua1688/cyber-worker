"""上网查：搜索结果解析、网页正文、直接读不到时换后台网页窗口、人机验证页不算内容。"""
import pytest

from cyber_worker.engine.ports.web import WebUnavailable
from cyber_worker.infra.web.lookup import HttpWebLookup, page_text, parse_ddg

DDG_PAGE = """<html><body>
<div class="result results_links result--ad"><a class="result__a" href="https://ads.example.com">广告</a></div>
<div class="result results_links"><h2><a class="result__a"
 href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fai.engineer%2Fspeakers%2Flauren-tan&rut=x">
Lauren Tan: Bio</a></h2><a class="result__snippet">Lauren Tan, known as <b>poteto</b>, is a member of the React team.</a></div>
<div class="result results_links"><a class="result__a" href="https://www.bilibili.com/video/BV12/">【土豆姐】演讲</a>
<div class="result__snippet">中英字幕</div></div>
</body></html>"""

ARTICLE = ("<html><head><title>强化学习的历史</title><script>var x = 1;</script></head><body><nav>首页 登录</nav>"
           "<article><h1>强化学习的历史</h1><p>" + "强化学习起源于心理学里的试错学习。" * 10 + "</p></article>"
           "<footer>版权所有</footer></body></html>")


def test_search_results_are_read_from_the_page_without_ads():
    got = parse_ddg(DDG_PAGE)
    assert [r.url for r in got] == ["https://ai.engineer/speakers/lauren-tan", "https://www.bilibili.com/video/BV12/"]
    assert got[0].title == "Lauren Tan: Bio" and "poteto" in got[0].snippet


def test_page_text_keeps_the_article_and_drops_scripts_and_menus():
    title, text = page_text(ARTICLE)
    assert title == "强化学习的历史" and "试错学习" in text
    assert "var x" not in text and "登录" not in text and "版权所有" not in text


def fake_get(pages):
    def get(url):
        got = pages.get(url)
        if isinstance(got, Exception):
            raise got
        if got is None:
            raise WebUnavailable("连不上")
        return url, "text/html; charset=utf-8", got.encode()
    return get


def test_search_filters_sites_and_says_when_the_engine_is_down():
    web = HttpWebLookup(get=lambda url: (url, "text/html", DDG_PAGE.encode()))
    assert [r.url for r in web.search("土豆姐", blocked=("bilibili.com",))] == ["https://ai.engineer/speakers/lauren-tan"]
    assert [r.url for r in web.search("土豆姐", allowed=("bilibili.com",))] == ["https://www.bilibili.com/video/BV12/"]
    with pytest.raises(WebUnavailable, match="连不上"):
        HttpWebLookup(get=fake_get({})).search("土豆姐")


def test_a_page_that_refuses_programs_is_read_in_the_hidden_browser():
    url = "https://zhuanlan.example.com/p/1"
    blocked = HttpWebLookup(get=fake_get({url: WebUnavailable("这个网页不让程序看（403），可能要登录")}),
                            render=lambda u: (u, "强化学习的历史", "强化学习起源于试错学习。" * 20))
    page = blocked.fetch(url)
    assert page.title == "强化学习的历史" and "试错学习" in page.text
    direct = HttpWebLookup(get=fake_get({url: ARTICLE}), render=lambda u: pytest.fail("直接读得到就不开后台网页窗口"))
    assert "试错学习" in direct.fetch(url).text
    with pytest.raises(WebUnavailable, match="403"):  # 后台网页窗口也读不到：照实说原来的原因
        HttpWebLookup(get=fake_get({url: WebUnavailable("这个网页不让程序看（403），可能要登录")}),
                      render=lambda u: None).fetch(url)


def test_a_verification_page_is_not_content():
    url = "https://blog.example.com/1"
    web = HttpWebLookup(get=fake_get({url: WebUnavailable("网站报错（521）")}),
                        render=lambda u: (u, "请进行安全验证(Security Verification)", "很抱歉，您访问的网站已开启安全防御" * 8))
    with pytest.raises(WebUnavailable, match="人机验证"):
        web.fetch(url)


BRAVE_PAGE = """<div class="snippet" data-pos="0" data-type="web"><a href="https://baike.baidu.com/item/x" class="l1">
<div class="site-name">Baidu Baike</div>
<div class="title search-snippet-title line-clamp-1" title="西安地铁_百度百科">西安地铁_百度百科</div></a>
<div class="generic-snippet"><div class="content desktop-default-regular">共有 <strong>12 条</strong> 线路</div></div></div>"""
SO_PAGE = """<li class="res-list" data-result-type="normal"><h3 class="res-title mark-nowrap" >
<a  href="https://www.so.com/link?m=abc" data-mdurl="https://www.xianrail.com/"><em>西安地铁</em>官网</a></h3>
<p class="res-desc"><span>西安市轨道交通集团</span></p></li>"""


def test_a_blocked_engine_hands_over_to_the_next_and_rests():
    from cyber_worker.infra.web import lookup
    asked = []

    def get(url):
        asked.append(url.split("/")[2])
        if "duckduckgo" in url:
            return url, "text/html", b"Unfortunately, bots use DuckDuckGo too. Please complete the following challenge"
        if "brave" in url:
            raise WebUnavailable("网站报错（429）")
        return url, "text/html; charset=utf-8", SO_PAGE.encode()

    web = HttpWebLookup(get=get)
    got = web.search("西安地铁")
    assert [r.url for r in got] == ["https://www.xianrail.com/"] and got[0].title == "西安地铁官网"
    assert asked == ["html.duckduckgo.com", "search.brave.com", "www.so.com"]
    web.search("西安地铁")
    assert asked[3:] == ["www.so.com"]  # 拦过我们的先歇着，不再每次去碰
    assert lookup.parse_brave(BRAVE_PAGE)[0].title == "西安地铁_百度百科"
    assert "12 条" in lookup.parse_brave(BRAVE_PAGE)[0].snippet


def test_an_engine_that_answers_with_no_results_is_believed():
    asked = []
    web = HttpWebLookup(get=lambda url: asked.append(url) or (url, "text/html", b"<html>No results</html>"))
    assert web.search("没人搜过的词") == [] and len(asked) == 1
