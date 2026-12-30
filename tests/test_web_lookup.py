"""上网查：搜索结果解析、网页正文、直接读不到时换后台网页窗口、人机验证页不算内容。"""
from contextlib import suppress
from urllib.parse import quote

import pytest

from cyber_worker.engine.ports.web import SearchResult, WebUnavailable
from cyber_worker.infra.web.lookup import HttpWebLookup, page_text, parse_ddg, parse_toutiao
from cyber_worker.infra.web.relevance import is_decoy, on_topic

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
                            render=lambda u: (u, "强化学习的历史", "强化学习起源于试错学习。" * 20, ""))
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
                        render=lambda u: (u, "请进行安全验证(Security Verification)", "很抱歉，您访问的网站已开启安全防御" * 8,
                                          ""))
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
    working = ["cn.bing.com", "so.toutiao.com", "www.so.com", "zh.wikipedia.org"]
    assert sorted(asked) == sorted([*working, "html.duckduckgo.com", "search.brave.com"])
    web.search("西安地铁")
    assert sorted(asked[6:]) == working  # 拦过我们的先歇着，不再每次去碰
    assert lookup.parse_brave(BRAVE_PAGE)[0].title == "西安地铁_百度百科"
    assert "12 条" in lookup.parse_brave(BRAVE_PAGE)[0].snippet


def test_an_engine_that_answers_with_no_results_is_believed():
    asked = []
    web = HttpWebLookup(get=lambda url: asked.append(url) or (url, "text/html", b"<html>No results</html>"))
    assert web.search("没人搜过的词") == [] and len(asked) == 6  # 都说没有：信它，不当成用不了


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
    with pytest.raises(WebUnavailable, match="open"):  # 网站拒绝了：菜单不当正文交回，说清改走哪条路
        HttpWebLookup(lister=lambda url: {**row, "refused": True}).list_page("https://ex.com/c")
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


def test_addresses_with_chinese_in_them_can_be_read(monkeypatch):
    """网址里带中文（中文百科、标签页）：发请求前按 UTF-8 百分号编码，已经编码过的不动。"""
    asked = []

    def opened(req, **kw):
        asked.append(req.full_url)
        raise OSError("到这里就够了")
    monkeypatch.setattr("urllib.request.urlopen", opened)
    from cyber_worker.infra.web import lookup
    for url in ("https://a.example/wiki/航天员", "https://a.example/wiki/%E8%88%AA"):
        with suppress(Exception):  # 只看发出去的网址
            lookup.get(url)
    assert asked == ["https://a.example/wiki/%E8%88%AA%E5%A4%A9%E5%91%98", "https://a.example/wiki/%E8%88%AA"]


def _toutiao_card(kind, title, url, snippet):
    inner = f"https://sou.toutiao.com/search/jump?url={quote(url, safe='')}&amp;aid=4916&amp;jtoken="
    return (f'<div data-druid-card-template-key="{kind}"><div class="cs-view cs-header"><a href="{inner}" '
            f'target="_blank">{title}</a></div><span class="text-underline-hover">{snippet}</span></div>')


def test_toutiao_results_carry_the_real_address():
    twice = "https://sou.toutiao.com/search/jump?url=" + quote("https://www.example.com/a", safe="") + "&aid=1"
    page = ('<div data-druid-card-template-key="SearchBar"><a href="/?dvpf=pc">首页</a></div>'
            + _toutiao_card("67-toutiao_web", "<em>电动牙刷</em>怎么选", "https://post.example.com/p/1/", "几个<em>价位</em>")
            + _toutiao_card("undefined-default", "电动牙刷开售", twice, "首发 899 元"))
    got = parse_toutiao(page)
    assert [(r.title, r.url, r.snippet) for r in got] == [
        ("电动牙刷怎么选", "https://post.example.com/p/1/", "几个价位"),
        ("电动牙刷开售", "https://www.example.com/a", "首发 899 元")]


def _bing_page(*titles):
    return "".join(f'<li class="b_algo"><h2><a href="https://e{i}.example.com/">{t}</a></h2><p></p></li>'
                   for i, t in enumerate(titles))


def test_a_page_of_decoys_is_not_a_result():
    query = "电动牙刷 899元 价格"
    decoys = _bing_page("稻壳阅读器官网", "ChatGPT", "深圳火锅排行", "汽车之家")
    real = _toutiao_card("67-toutiao_web", "电动牙刷价格对比", "https://post.example.com/1", "899 元这一档")

    def get(url):
        if "bing" in url:
            return url, "text/html", decoys.encode()
        if "toutiao" in url:
            return url, "text/html", real.encode()
        raise WebUnavailable("连不上")
    assert [r.url for r in HttpWebLookup(get=get).search(query)] == ["https://post.example.com/1"]

    def only_decoys(url):
        if "bing" in url:
            return url, "text/html", decoys.encode()
        raise WebUnavailable("连不上")
    with pytest.raises(WebUnavailable, match="不相干"):
        HttpWebLookup(get=only_decoys).search(query)


@pytest.mark.parametrize("query,titles,decoy", [
    ("李白 出生地", ["李白究竟何许人也", "李白籍贯与故里", "李白（唐代诗人）"], False),
    ("萧申克的救赎 影评", ["肖申克的救赎", "肖申克的救赎 豆瓣", "电影推荐"], False),  # 写错一个字的也搜得到
    ("Python asyncio timeout 用法", ["asyncio timeouts", "python 协程", "配置 timeout"], False),
    ("牧神记 最新一集 更新到第几集", ["牧（汉语文字）", "牧 mù - 汉典", "牧的意思"], True),
])
def test_decoys_are_told_by_how_many_query_terms_appear(query, titles, decoy):
    assert is_decoy(query, [SearchResult(t, f"https://e{i}.example.com/", "") for i, t in enumerate(titles)]) is decoy


def test_many_words_at_once_are_spread_over_the_engines():
    """六个词各问遍六家就是三十六个请求，很快被拦：词多时每个只问几家。"""
    import threading
    from concurrent.futures import ThreadPoolExecutor, wait

    from cyber_worker.infra.web.lookup import ENGINES, FEW, WIDE
    asked, gate = [], threading.Event()

    def slow(url):
        asked.append(url)
        gate.wait(3)
        return url, "text/html", f"{DDG_PAGE}No results".encode()
    web = HttpWebLookup(get=slow)
    with ThreadPoolExecutor(6) as pool:
        jobs = [pool.submit(web.search, "土豆姐") for _ in range(6)]
        threading.Timer(0.3, gate.set).start()
        wait(jobs)
    assert len(asked) == WIDE * len(ENGINES) + (6 - WIDE) * FEW


def test_an_engine_that_keeps_giving_unrelated_pages_rests():
    seen = []

    def get(url):
        seen.append(url)
        return url, "text/html", DDG_PAGE.encode()
    web = HttpWebLookup(get=get)
    for _ in range(3):
        with suppress(WebUnavailable):
            web.search("杭州种植牙价格")
    ddg = [u for u in seen if "duckduckgo" in u]
    assert len(ddg) == 2  # 连着两次不相干，第三次先不问它


SO_ROW = '<li class="res-list"><h3 class="res-title"><a data-mdurl="https://ex.com/1" href="#">天气预报</a></h3><p>天气</p></li>'


def test_when_the_engines_in_turn_all_refuse_the_rest_are_asked():
    from cyber_worker.infra.web import lookup as mod
    asked = []

    def fake(url):
        asked.append(url)
        if "so.com/s?" in url:
            return url, "text/html; charset=utf-8", SO_ROW.encode()
        raise WebUnavailable("网站报错（429）")

    web = HttpWebLookup(get=fake)
    web._running, web._turn = mod.WIDE, 3  # 词多，轮到的三家里没有 360
    assert [r.url for r in web.search("天气")] == ["https://ex.com/1"]
    assert len(asked) == len(mod.ENGINES)


def test_an_engine_that_keeps_refusing_rests_longer_each_time(monkeypatch):
    from cyber_worker.infra.web import lookup as mod
    now = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    web, rests = HttpWebLookup(get=lambda url: None), []
    for _ in range(6):
        web._rest(mod.DDG)
        web._rest(mod.DDG)  # 同时发出去的另一个词也被拦：不重复算
        rests.append(web._blocked[mod.DDG] - now[0])
        now[0] = web._blocked[mod.DDG]
    assert rests[:3] == [600, 1200, 2400] and rests[-1] == mod.BLOCK_MAX


def test_wikipedia_is_not_asked_about_long_queries():
    asked = []

    def fake(url):
        asked.append(url)
        return url, "text/html; charset=utf-8", b"<html></html>"

    web = HttpWebLookup(get=fake)
    with suppress(WebUnavailable):
        web.search("长安大学 2024 河南 录取位次")
    assert asked and not any("wikipedia" in u for u in asked)
    with suppress(WebUnavailable):
        web.search("长安大学")
    assert any("wikipedia" in u for u in asked)


def test_years_do_not_count_and_one_good_row_is_kept_without_the_padding():
    query = "杭州 新白鹿 外婆家 人均消费 2025 2026"
    good = SearchResult("外婆家人均消费", "https://e1.example.com/", "")
    rows = [good, SearchResult("安庆市公共资源交易网", "https://e2.example.com/", ""),
            SearchResult("香溢大厦", "https://e3.example.com/", "")]
    assert on_topic(query, rows) == [good]
    assert on_topic(query, rows[1:]) == [] and is_decoy(query, rows[1:]) and not is_decoy(query, [])


def test_the_last_engine_standing_does_not_rest_for_unrelated_pages():
    from cyber_worker.infra.web import lookup as mod
    web = HttpWebLookup(get=lambda url: (url, "text/html", DDG_PAGE.encode()))
    for e in mod.ENGINES:
        if e[0] != mod.DDG:
            web._blocked[e[0]] = mod.time.monotonic() + 500
    for _ in range(3):
        with pytest.raises(WebUnavailable, match="不相干"):
            web.search("杭州种植牙价格")


def test_when_all_rest_the_browser_is_offered_instead_of_a_long_wait():
    from cyber_worker.infra.web import lookup as mod
    web = HttpWebLookup(get=lambda url: None)
    for sec, told in ((400, "baidu.com"), (12, "再搜")):
        web._blocked = {e[0]: mod.time.monotonic() + sec for e in mod.ENGINES}
        with pytest.raises(WebUnavailable, match=told):
            web.search("天气")


SHELL = b"<html><title>\xe6\x90\x9c\xe7\xb4\xa2</title><script>var a=1</script></html>"


def test_an_empty_shell_is_a_silent_block_not_no_results():
    """整页没有结果、也没说「没有找到」：是在拦我们，不能当成网上没有。"""
    web = HttpWebLookup(get=lambda url: (url, "text/html", b"{}" if "wikipedia" in url else SHELL))
    with pytest.raises(WebUnavailable, match=r"空页.*baidu\.com"):
        web.search("瑜伽裤 平替")


def test_an_empty_shell_is_made_up_for_by_the_others():
    from cyber_worker.infra.web import lookup as mod

    def fake(url):
        return url, "text/html; charset=utf-8", SO_ROW.encode() if "so.com/s?" in url else SHELL
    web = HttpWebLookup(get=fake)
    web._running, web._turn = mod.WIDE, 3
    assert [r.url for r in web.search("天气")] == ["https://ex.com/1"]
