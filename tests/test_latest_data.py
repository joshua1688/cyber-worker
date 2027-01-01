"""会变的事优先用新的：必应的日期留着、新的排前面、只有旧来源撑着的退回、没查就写死的退回。"""
import json
import threading
from datetime import date
from types import SimpleNamespace

from cyber_worker.engine import cite, final_check, freshness, stale_claims, touch_up
from cyber_worker.engine.ports.web import SearchResult, fuse
from cyber_worker.infra.web.lookup import parse_bing

TODAY = date(2026, 12, 27)
OLD, NEW = date(2025, 3, 5), date(2026, 12, 20)


def row(name, day=None):
    return SearchResult(name, f"https://a.cn/news/{name}", "摘要", day)


def test_the_date_bing_shows_is_kept():
    page = ('<li class="b_algo"><h2><a href="https://a.cn/x">价格</a></h2><p>2024年3月5日 · 售价 3999 元</p></li>'
            '<li class="b_algo"><h2><a href="https://a.cn/y">价格</a></h2><p>售价 3999 元</p></li>')
    first, second = parse_bing(page)
    assert first.published == date(2024, 3, 5) and first.snippet == "售价 3999 元" and second.published is None
    longer = SearchResult("价格", first.url, "没有日期、但是更长的一段摘要")
    for lists in ([[first], [longer]], [[longer], [first]]):  # 几家合成一份，日期不丢
        (got,) = fuse(lists)
        assert got.published == date(2024, 3, 5) and got.snippet == longer.snippet


def test_newer_goes_first_only_when_about_as_relevant():
    got = freshness.newest_first([row("old", OLD), row("none"), row("new", NEW)], TODAY)
    assert [r.title for r in got] == ["new", "none", "old"]
    far = [row("old", OLD), *(row(f"n{i}") for i in range(8)), row("new", NEW)]
    names = [r.title for r in freshness.newest_first(far, TODAY)]
    assert names.index("old") < names.index("new")  # 差得远的新文章压不过对题的


def test_a_standing_page_is_not_old_because_of_its_date():
    day = date(2011, 7, 17)
    assert freshness.dated(SearchResult("下载", "https://www.a.org/getit/", "摘要", day), TODAY) is None
    assert freshness.dated(SearchResult("文章", "https://www.a.org/article/9", "摘要", day), TODAY) == day
    assert freshness.dated(SearchResult("下载", "https://www.a.org/getit/", "摘要", NEW), TODAY) == NEW


def sources(day, volatile=True):
    s = cite.Sources()
    s.add("某手机", "https://a.cn/1", "售价 3999 元，校长是张三", day, volatile)
    return s


def test_old_sources_cannot_stand_for_now():
    for said in ("售价 3999 元[1]。", "现任校长是张三[1]。"):
        ask, told = stale_claims.flaw(said, sources(OLD), TODAY, False)
        assert "2025 年 3 月" in ask and "web_search" in ask and "旧资料" in told
        assert "web_search" not in stale_claims.flaw(said, sources(OLD), TODAY, True)[0]
        assert touch_up.doubts(said, sources(OLD))
        for fine in (sources(NEW), sources(None), sources(OLD, volatile=False)):
            assert stale_claims.flaw(said, fine, TODAY, False) is None
    for said in ("2025 年 3 月时售价 3999 元[1]。", "机身是金属的[1]。", "现价没查到[1]。"):
        assert stale_claims.flaw(said, sources(OLD), TODAY, False) is None


def test_undated_results_are_labelled_only_when_it_matters():
    assert freshness.told(None, TODAY, True) == "日期不明" and freshness.told(None, TODAY) == ""


class FakeLLM:
    def __init__(self):
        self.asks = 0

    def chat(self, messages, **kw):
        self.asks += 1
        return json.dumps({"missing": [{"ask": "校长", "why": "没写全"}],
                           "unsure": [{"quote": "现任校长是张三"}]}, ensure_ascii=False)


def test_a_short_answer_from_memory_is_checked():
    llm = FakeLLM()
    got = final_check.review(llm, "校长是谁", "现任校长是张三。", looked=False, idle=True)
    assert got.unsure == ("现任校长是张三",) and not got.missing and "web_search" in got.told()
    assert not final_check.review(llm, "校长是谁", "现任校长是张三。", looked=True, idle=False)
    assert not final_check.review(llm, "几点了", "三点", looked=False, idle=True) and llm.asks == 1


def test_the_search_result_puts_new_first_and_says_when_nothing_is_recent():
    from cyber_worker.automation.agent.tools.web import NONE_RECENT, WebTools

    class Web:
        def __init__(self):
            self.rows = [row("old", date(2020, 1, 1)), row("none"), row("new", date.today())]

        def search(self, query, count=8, allowed=(), blocked=()):
            return self.rows
    web = Web()
    host = SimpleNamespace(web=web, _lock=threading.RLock(), _touch=lambda: None,
                           _begin=lambda *a: SimpleNamespace(failed=False))
    run = SimpleNamespace(sources=cite.Sources(), text="查", intent="")

    def ask(fresh):
        return WebTools._web_tool(host, run, "web_search", {"query": "价格", "fresh": fresh}, "")
    text = ask(True)
    assert text.index("a.cn/news/new") < text.index("a.cn/news/old") and "日期不明" in text and NONE_RECENT not in text
    assert all(s.volatile for s in run.sources.items)
    web.rows = web.rows[:2]
    assert NONE_RECENT in ask(True) and NONE_RECENT not in ask(False)


def test_told_to_look_online_means_really_looking():
    from cyber_worker.engine.voice.deliverable import wants_proof
    for said in ("上网查一下彩虹是怎么形成的", "你去网上搜搜这个牌子", "联网查下"):
        assert wants_proof(said)
    for said in ("不用上网查，直接说", "别上网搜", "我在网上查到一个说法", "你能上网查东西吗", "彩虹是怎么形成的"):
        assert not wants_proof(said)


def test_a_page_left_open_is_compared_not_taken_as_looking():
    llm = FakeLLM()
    page = "某学校简介\n创办于 1950 年"
    got = final_check.review(llm, "校长是谁", "现任校长是张三。", looked=False, idle=True, on_screen=page)
    assert got.unsure == ("现任校长是张三",)  # 画面上没写：凭记忆答的
    shown = page + "\n现任校长是张三，到任两年"
    assert "现任校长是张三" in final_check.ON_SCREEN.format(shown)
    assert not final_check.review(llm, "校长是谁", "现任校长是张三。", looked=False, idle=True, on_screen=shown)


def test_figures_on_the_open_page_are_not_from_memory():
    class Price:
        def chat(self, messages, **kw):
            assert "3999" in messages[-1].content
            return json.dumps({"unsure": [{"quote": "卖 3999 元"}, {"quote": "旧款 2999 元"}]}, ensure_ascii=False)
    got = final_check.review(Price(), "多少钱", "卖 3999 元，旧款 2999 元。", looked=False, idle=True, on_screen="到手价 ¥3999")
    assert got.unsure == ("旧款 2999 元",)


def test_only_a_task_that_did_nothing_hands_over_the_open_page():
    from cyber_worker.automation.agent.guards.finish import review_problems
    from cyber_worker.engine import planner
    calls = []
    rt = SimpleNamespace(final_review=lambda *a: calls.append(a[2:5]))

    def ask(steps=(), done=(), found=None, seen=((1, "旧网页"),)):
        run = SimpleNamespace(text="校长是谁", cards=[], steps=list(steps), sources=found or cite.Sources(), feed=None)
        task = SimpleNamespace(steers=[], done=list(done), viewed=["翻过的"])
        review_problems(rt, SimpleNamespace(run=run, task=task, seen=list(seen), args={}), "现任校长是张三。")
        return calls[-1]
    assert ask() == (False, True, "旧网页\n翻过的")
    assert ask(steps=[SimpleNamespace(name="点了一下")]) == (True, False, "")
    assert ask(done=[f"搜索：{planner.DATA_OPEN}……"]) == (True, False, "") == ask(found=sources(NEW))
    assert ask(done=["查 记忆：……"]) == (True, False, "")
    rt._history = [("地址解放路 18 号", "写好了")]  # 上一句亲口说的不算没查过
    assert ask() == (False, True, "旧网页\n翻过的\n地址解放路 18 号\n写好了")


def test_a_standing_page_that_was_read_is_not_old_either():
    from cyber_worker.infra.web.lookup import HttpWebLookup
    body = ("<html><title>下载</title><body><main><p>2020-10-09</p><p>"
            + "最新版本是 3.15，" * 80 + "</p></main></body></html>").encode()
    web = HttpWebLookup(get=lambda url: (url, "text/html; charset=utf-8", body))
    assert web.fetch("https://www.a.org/downloads/").published is None
    assert web.fetch("https://www.a.org/article/9").published == date(2020, 10, 9)


def test_a_fact_that_may_have_changed_is_never_answered_from_memory_in_chat():
    from cyber_worker.engine.chat import Hunch, quick_chat

    class Chat:
        def chat(self, messages, **kw):
            return json.dumps({"asks": "现况", "route": "chat", "answer": "老板是张三"}, ensure_ascii=False)
    got = quick_chat(Chat(), "那家公司老板叫什么来着")
    assert isinstance(got, Hunch) and "张三" not in got.text
