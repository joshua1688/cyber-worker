"""搜索时顺手打开前几页：读到的换成相关段落，读不了的写明，慢的不等。"""
from __future__ import annotations

import time

from cyber_worker.automation.agent.tools import search_peek
from cyber_worker.engine.ports.web import SearchResult, WebPage, WebUnavailable

WANT = "甲地到乙地 高铁 票价"
FACT = "甲地到乙地高铁二等座票价 112 元，全程 1 小时 40 分。"


def result(name: str) -> SearchResult:
    return SearchResult(name, f"https://{name}.example.com/x", "甲地到乙地的摘要…")


class Web:
    def peek(self, url: str, max_chars: int = 6000) -> WebPage:
        if "slow" in url:
            time.sleep(0.5)
        if "gone" in url:
            raise WebUnavailable("这个网页不存在（404）")
        if "script" in url:
            raise WebUnavailable("这个网页的正文要靠脚本才显示，直接读读不出来")
        return WebPage(url, "页", ("别的内容。" * 300 + "\n" + FACT)[-max_chars:])


def test_pages_are_read_together_and_a_slow_one_is_not_waited_for():
    rows = [result(x) for x in ("good", "slow", "gone", "script")]
    began = time.monotonic()
    got = search_peek.look(Web(), rows, seconds=0.15)
    assert time.monotonic() - began < 0.4
    assert rows[1].url not in got and isinstance(got[rows[0].url], WebPage)
    assert search_peek.closed(got[rows[2].url]) and not search_peek.closed(got[rows[3].url])  # 靠脚本的 web_fetch 还能读
    assert search_peek.look(object(), rows) == {} and search_peek.look(Web(), []) == {}


def test_only_a_passage_on_the_topic_replaces_the_snippet():
    page = Web().peek("https://good.example.com/x", max_chars=9000)
    part = search_peek.passage(page, "甲地到乙地的摘要…", ["丙地 天气", WANT])
    assert "112 元" in part and len(part) <= search_peek.ROOM * 2
    assert not search_peek.passage(WebPage("u", "首页", "欢迎光临，登录，注册，联系我们"), "甲地到乙地的摘要…", [WANT])


def test_the_official_text_of_a_rule_is_given_in_full():
    lines = [f"第{i}条 旅客携带物品禁止事项说明，按照有关部门公布的目录执行。" for i in range(40)]
    rule = "\n".join([*lines, "酒类饮品累计不超过 3000 毫升"])
    blog, law = "https://blog.example.com/a", "https://www.gov.cn/gongbao/1.htm"
    results = [SearchResult("白酒规定一次看懂", blog, "白酒"), SearchResult("禁止携带物品目录", law, "禁止携带物品")]
    pages = {u: WebPage(u, "", rule) for u in (blog, law)}
    assert search_peek.rules(results, pages) == law
    assert not search_peek.rules(results[:1], pages) and not search_peek.rules(results, {blog: pages[blog]})
    queries = ["旅客 携带 禁止 目录"]
    assert "3000 毫升" in search_peek.passage(pages[law], "禁止携带物品", queries, search_peek.RULES_ROOM)
    assert "3000 毫升" not in search_peek.passage(pages[law], "禁止携带物品", queries)


def test_a_question_about_rules_also_searches_official_sites():
    assert search_peek.official_query(["甲地 天气", "高铁 带白酒 规定"]) == "高铁 带白酒 规定"
    assert not search_peek.official_query(["甲地 天气", "手机 标准版 价格"])
    office = [SearchResult("白酒能带上高铁吗?-甲市发改委", "https://a.gov.cn/1", ""),
              SearchResult("白酒能带上高铁吗?-甲市发改委（转）", "https://b.gov.cn/1", ""),
              SearchResult("限带目录", "https://c.gov.cn/1", "")]
    got = search_peek.with_official([result("blog"), office[2]], office)
    assert [r.url for r in got] == ["https://a.gov.cn/1", "https://c.gov.cn/1", "https://blog.example.com/x"]
