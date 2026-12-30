"""断网：很快认出来，程序自己等网回来接着做，一直没回来才照实说。"""
import threading
import time
from contextlib import nullcontext
from types import SimpleNamespace as NS

import pytest

from cyber_worker.automation.agent.tools import net_wait
from cyber_worker.automation.live import LiveRunner, Run
from cyber_worker.engine.ports.web import NetworkDown, SearchResult, WebUnavailable
from cyber_worker.infra.web import online as net
from cyber_worker.infra.web.lookup import HttpWebLookup


def cut_off(url):
    raise WebUnavailable("连不上：Connection reset by peer")


def test_one_answer_is_enough_to_be_online():
    assert net.online(lambda url: "apple" in url) and not net.online(lambda url: False)


def test_only_a_204_or_apples_success_counts(monkeypatch):
    """公共 Wi-Fi 的登录页回 200：网还没通。"""
    pages = ((204, b"", True), (200, b"<BODY>Success</BODY>", True), (200, b"<h1>Wi-Fi login</h1>", False))
    for status, body, ok in pages:
        got = NS(status=status, read=lambda n, body=body: body)
        monkeypatch.setattr(net.urllib.request, "urlopen", lambda *a, got=got, **k: nullcontext(got))
        assert net.reachable("https://example.com/generate_204") is ok


def test_a_dead_network_is_told_from_a_dead_site():
    for act in (lambda w: w.search("小米 17"), lambda w: w.fetch("https://example.com"), lambda w: w.list_page("https://example.com")):
        with pytest.raises(NetworkDown):
            act(HttpWebLookup(get=cut_off, lister=lambda url: None, probe=lambda: False))
        with pytest.raises(WebUnavailable) as e:
            act(HttpWebLookup(get=cut_off, lister=lambda url: None, probe=lambda: True))
        assert not isinstance(e.value, NetworkDown)


def test_engines_that_hang_are_not_waited_for_when_offline(monkeypatch):
    monkeypatch.setattr("cyber_worker.infra.web.lookup.SLOW", 0.1)
    began = time.monotonic()
    with pytest.raises(NetworkDown):
        HttpWebLookup(get=lambda url: time.sleep(1.5) or cut_off(url), probe=lambda: False).search("小米 17")
    assert time.monotonic() - began < 1


class Web:
    def __init__(self, back_after):
        self.left, self.searches = back_after, 0

    def online(self):
        self.left -= 1
        return self.left < 0

    def search(self, query, count=8, allowed=(), blocked=()):
        self.searches += 1
        if self.left >= 0:
            raise NetworkDown("这台电脑现在上不了网")
        return [SearchResult("小米 17 价格", "https://example.com/1", "4499 元")]


@pytest.fixture
def quick(monkeypatch):
    real = net_wait.until_back
    monkeypatch.setattr(net_wait, "until_back", lambda *a: real(*a, limit=0.3, every=0.02))


def test_the_search_goes_on_by_itself_when_the_network_is_back(quick):
    r, run = LiveRunner(None), Run("r1", "小米 17 多少钱")
    r.web = Web(back_after=2)
    said = r._web_tool(run, "web_search", {"query": "小米 17"}, "")
    assert "4499" in said and r.web.searches == 2
    assert run.steps[-1].progress is None and not run.steps[-1].failed


def test_a_network_that_stays_down_is_reported_once(quick):
    r, run = LiveRunner(None), Run("r1", "小米 17 多少钱")
    r.web = Web(back_after=10_000)
    said = r._web_tool(run, "web_search", {"queries": ["小米 17", "iPhone 17"], "query": "小米 17"}, "")
    assert "断网了" in said and "别再试" in said and "reset" not in said and run.steps[-1].failed


def test_stopping_ends_the_wait():
    stop = threading.Event()
    stop.set()
    rt = NS(web=NS(online=lambda: False), _touch=lambda: None)
    began = time.monotonic()
    got = net_wait.until_back(rt, NS(progress=None), stop, lambda: NetworkDown("断"), lambda x: isinstance(x, NetworkDown))
    assert isinstance(got, NetworkDown) and time.monotonic() - began < 1
