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


def test_engines_are_asked_together_and_a_blocked_one_rests():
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
    assert sorted(asked) == ["cn.bing.com", "html.duckduckgo.com", "search.brave.com", "www.so.com", "zh.wikipedia.org"]
    web.search("西安地铁")
    assert sorted(asked[5:]) == ["cn.bing.com", "www.so.com", "zh.wikipedia.org"]  # 拦过我们的先歇着，不再每次去碰
    assert lookup.parse_brave(BRAVE_PAGE)[0].title == "西安地铁_百度百科"
    assert "12 条" in lookup.parse_brave(BRAVE_PAGE)[0].snippet


def test_an_engine_that_answers_with_no_results_is_believed():
    asked = []
    web = HttpWebLookup(get=lambda url: asked.append(url) or (url, "text/html", b"<html>No results</html>"))
    assert web.search("没人搜过的词") == [] and len(asked) == 5  # 都说没有：信它，不当成用不了


def test_results_from_several_engines_are_fused_by_rank():
    from cyber_worker.engine.ports.web import SearchResult, fuse, url_key
    a = [SearchResult("A", "https://www.a.com/x/", "短"), SearchResult("B", "https://b.com", "")]
    b = [SearchResult("A 页", "https://a.com/x?utm_source=s", "长一点的摘要"), SearchResult("C", "https://c.com", "")]
    got = fuse([a, b])
    assert got[0].title in ("A", "A 页") and len(got) == 3  # 两家都排第一的在最前，同一网页只一条
    assert got[0].snippet == "长一点的摘要"
    assert url_key("https://www.A.com/x/#top") == url_key("http://a.com/x?utm_medium=y") == "a.com/x"


def test_list_page_turns_the_scripts_rows_into_groups_and_reports_walls():
    import pytest

    from cyber_worker.engine.ports.web import WebUnavailable
    from cyber_worker.infra.web import HttpWebLookup
    row = {"url": "https://ex.com/c", "title": "分类", "head": "", "next": "https://ex.com/c/page/2", "page": 1, "last": 9,
           "groups": [[{"url": "https://ex.com/v/1", "title": "一", "text": "一 昨天"}, {"title": "没有链接"}], []]}
    got = HttpWebLookup(lister=lambda url: row).list_page("https://ex.com/c")
    assert [it.title for it in got.groups[0]] == ["一"] and len(got.groups) == 1 and got.last == 9 and got.next.endswith("/2")
    login = {**row, "groups": [], "head": "登录后查看更多"}
    with pytest.raises(WebUnavailable, match="登录"):
        HttpWebLookup(lister=lambda url: login).list_page("https://ex.com/c")
    with pytest.raises(WebUnavailable, match="人机验证"):
        HttpWebLookup(lister=lambda url: {**row, "title": "安全限制"}).list_page("https://ex.com/c")
    with pytest.raises(WebUnavailable, match="后台"):
        HttpWebLookup().list_page("https://ex.com/c")


BING_PAGE = """<ol id="b_results"><li class="b_algo" data-id><div class="b_tpcn"></div><h2 class="">
<a href="https://sqlite.org/index.html" h="ID=1">SQLite <strong>Home</strong> Page</a></h2><div class="b_caption">
<p class="b_lineclamp2">2026年10月25日&ensp;&#0183;&ensp;SQLite is a C-language library.</p></div></li></ol>"""
WIKI_JSON = '{"query": {"search": [{"title": "SQLite", "snippet": "<span class=\\"searchmatch\\">SQLite</span>是一种数据库"}]}}'


def test_bing_and_wikipedia_results_are_read():
    from cyber_worker.infra.web import lookup
    got = lookup.parse_bing(BING_PAGE)
    assert got[0].url == "https://sqlite.org/index.html" and got[0].title == "SQLite Home Page"
    assert got[0].snippet == "SQLite is a C-language library."  # 开头的日期不进摘要
    wiki = lookup.parse_wiki(WIKI_JSON)
    assert wiki[0].url == "https://zh.wikipedia.org/wiki/SQLite" and wiki[0].snippet == "SQLite是一种数据库"
    assert lookup.parse_wiki("不是 JSON") == []
    own = SO_PAGE.replace("https://www.xianrail.com/", "https://ai.so.com/search?q=x")
    assert lookup.parse_so(own) == []  # 360 自己的 AI 摘要页不算结果
