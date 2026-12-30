"""拦广告 / 统计上报：按主机名拦，网页本身不拦，放行名单整站不拦，拦下的不进记录。"""

from __future__ import annotations

import socket

from cyber_worker.automation.netcap.block import BLOCKED, BlockInterceptor, blocked_host
from cyber_worker.automation.netcap.certs import Authority
from cyber_worker.automation.netcap.model import Exchange
from cyber_worker.automation.netcap.proxy import CaptureProxy


def _ex(url: str, dest: str = "empty", referer: str = "https://www.bilibili.com/video/1") -> Exchange:
    return Exchange(id="x", started=0.0, method="GET", url=url,
                    req_headers=[("Sec-Fetch-Dest", dest), ("Referer", referer)])


def test_ad_and_beacon_hosts_are_known_but_ordinary_hosts_are_not():
    for host in ("hm.baidu.com", "ad.doubleclick.net", "www.google-analytics.com", "data.bilibili.com",
                 "log.example.com", "stat-3.example.com.cn", "mcs.zijieapi.com", "ads.example.org"):
        assert blocked_host(host), host
    for host in ("api.bilibili.com", "www.baidu.com", "example.com", "login.example.com", "static.example.com",
                 "admin.example.com", "logo.example.com", "statics.example.com"):
        assert not blocked_host(host), host


def test_pages_are_never_blocked_and_scripts_get_an_empty_script():
    b = BlockInterceptor()
    assert b.on_request(_ex("https://ads.example.org/", dest="document")) is None
    assert b.on_request(_ex("https://ads.example.org/frame", dest="iframe")) is None
    js = b.on_request(_ex("https://hm.baidu.com/hm.js?abc", dest="script"))
    assert js is not None and js.status == 200 and js.reason == BLOCKED and js.resp_body == b""
    ping = b.on_request(_ex("https://data.bilibili.com/log/web?x=1"))
    assert ping is not None and ping.status == 204
    assert b.counts["bilibili.com"] == 2
    assert b.on_request(_ex("https://api.bilibili.com/x/v2/reply")) is None


def test_allowed_sites_are_left_alone():
    b = BlockInterceptor({"bilibili.com"})
    assert b.on_request(_ex("https://data.bilibili.com/log/web")) is None  # 网站本身在放行名单
    assert b.on_request(_ex("https://hm.baidu.com/hm.gif")) is None  # 发起它的网页在放行名单


def test_blocked_requests_are_answered_by_the_proxy_and_not_recorded(tmp_path):
    from cyber_worker.automation.netcap.service import CaptureService
    from cyber_worker.infra.sqlite.netcap_store import SqliteExchangeStore
    svc = CaptureService(tmp_path, SqliteExchangeStore(tmp_path))
    got: list[Exchange] = []
    proxy = CaptureProxy(Authority(tmp_path / "ca"), lambda ex: (got.append(ex), svc._got(ex)),
                         interceptors=[BlockInterceptor()])
    port = proxy.start()
    try:
        s = socket.create_connection(("127.0.0.1", port), 5)
        s.sendall(b"GET http://log.nowhere.invalid/t?e=view HTTP/1.1\r\nHost: log.nowhere.invalid\r\n"
                  b"Connection: close\r\n\r\n")
        s.settimeout(5)
        raw = s.recv(4096)
    finally:
        proxy.stop()
    assert raw.startswith(b"HTTP/1.1 204")
    assert got and got[0].reason == BLOCKED and svc._queue.empty()


EASYLIST = """[Adblock Plus 2.0]
! Title: test
||adserver.example^
||cdn.example/ads/*$script,third-party
/banner/*/img^
@@||adserver.example/ok.js$script
||tracker.example^$domain=news.example|~safe.news.example
example.com##.ad-box
||popup.example^$popup
"""


def test_adblock_rules_block_by_host_path_type_party_and_domain():
    from cyber_worker.automation.netcap.filters import FilterSet
    f = FilterSet()
    assert f.add(EASYLIST) == 5  # 隐藏元素、popup 不算
    page = "www.news.example"
    assert f.blocks("https://a.adserver.example/x.gif", "a.adserver.example", "image", True, page)
    assert not f.blocks("https://adserver.example/ok.js", "adserver.example", "script", True, page)  # 例外
    assert f.blocks("https://cdn.example/ads/a.js", "cdn.example", "script", True, page)
    assert not f.blocks("https://cdn.example/ads/a.js", "cdn.example", "image", True, page)  # 类型不对
    assert not f.blocks("https://cdn.example/ads/a.js", "cdn.example", "script", False, "cdn.example")  # 本站
    assert f.blocks("https://x.example/banner/1/img?a", "x.example", "image", False, page)
    assert f.blocks("https://tracker.example/t", "tracker.example", "ping", True, page)
    assert not f.blocks("https://tracker.example/t", "tracker.example", "ping", True, "safe.news.example")
    assert not f.blocks("https://adserver.example/", "adserver.example", "document", True, page)  # 网页本身


def test_downloaded_lists_replace_the_builtin_guess(tmp_path):
    from cyber_worker.infra import filter_lists
    got = filter_lists.refresh(tmp_path, download=lambda urls: EASYLIST if "easylist.txt" in urls[0] else None)
    assert got == ["easylist"]
    assert filter_lists.refresh(tmp_path, download=lambda urls: EASYLIST) == ["easyprivacy", "easylistchina"]
    assert filter_lists.refresh(tmp_path, download=lambda urls: EASYLIST) == []  # 还新：不再下
    b = BlockInterceptor()
    b.use(filter_lists.load(tmp_path))
    assert b.on_request(_ex("https://a.adserver.example/x.gif", dest="image")) is not None
    assert b.on_request(_ex("https://log.example.com/t")) is None  # 有规则时不再按子域名前缀猜
    assert b.on_request(_ex("https://hm.baidu.com/hm.js", dest="script")) is not None  # 自带清单照样拦
