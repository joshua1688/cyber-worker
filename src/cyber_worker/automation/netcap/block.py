"""内容拦截（content blocking）：广告、统计上报的请求在代理里直接回空，不发给网站。

网页加载更快、请求少，抓包里也少了噪音（认列表、找接口更准）。规则用 uBlock Origin 默认开的那几份
（EasyList、EasyPrivacy，加 EasyList China；运行时下载，见 infra/filter_lists.py，规则解析在 filters.py）；
还没下好时用自带的常见广告 / 统计域名清单 + 统计上报常用的子域名前缀。网页本身（document）从不拦。
脚本回一个空脚本（网页等它加载不会报错），其余回 204。拦下的不进抓包记录，只计数。
"""

from __future__ import annotations

import re
import time
from collections import Counter

from cyber_worker.automation.netcap import sites
from cyber_worker.automation.netcap.filters import DEST, FilterSet
from cyber_worker.automation.netcap.model import Exchange, header
from cyber_worker.automation.netcap.proxy import Interceptor

BLOCKED = "Blocked"  # 拦下的那条的 reason：记录线程认这个，不存

# 广告、统计、监控上报的主机（后缀匹配：写 doubleclick.net 也拦 ad.doubleclick.net）
HOSTS = frozenset({
    # 通用广告 / 统计
    "doubleclick.net", "googlesyndication.com", "googleadservices.com", "google-analytics.com",
    "googletagmanager.com", "googletagservices.com", "adservice.google.com", "pagead2.googlesyndication.com",
    "analytics.google.com", "stats.g.doubleclick.net", "app-measurement.com",
    "scorecardresearch.com", "hotjar.com", "hotjar.io", "clarity.ms", "bat.bing.com", "mc.yandex.ru",
    "api.segment.io", "cdn.segment.com", "mixpanel.com", "api.amplitude.com", "cdn.amplitude.com",
    "bam.nr-data.net", "js-agent.newrelic.com", "ingest.sentry.io", "browser.sentry-cdn.com",
    "criteo.com", "criteo.net", "taboola.com", "outbrain.com", "adnxs.com", "amazon-adsystem.com",
    "adsrvr.org", "rubiconproject.com", "pubmatic.com", "openx.net", "moatads.com", "quantserve.com",
    "chartbeat.com", "chartbeat.net", "branch.io", "appsflyer.com", "adjust.com", "braze.com",
    "fullstory.com", "mouseflow.com", "crazyegg.com", "optimizely.com", "heap.io", "heapanalytics.com",
    "ads.reddit.com", "events.reddit.com", "ads-api.twitter.com",
    "analytics.twitter.com", "static.ads-twitter.com", "ads.linkedin.com", "px.ads.linkedin.com",
    # 国内常见
    "hm.baidu.com", "cpro.baidu.com", "pos.baidu.com", "cbjs.baidu.com", "eclick.baidu.com",
    "cnzz.com", "umeng.com", "umengcloud.com", "growingio.com", "mmstat.com", "tanx.com",
    "mcs.zijieapi.com", "mon.zijieapi.com", "mssdk.bytedance.com", "log.snssdk.com", "mcs.snssdk.com",
    "pingjs.qq.com", "pingtcss.qq.com", "ta.qq.com", "beacon.qq.com", "tajs.qq.com", "gdt.qq.com",
    "data.bilibili.com", "cm.bilibili.com", "irs01.com", "miaozhen.com", "admaster.com.cn",
    "doubleverify.com", "zampdsp.com", "adview.cn", "ipinyou.com", "mediav.com",
})

# 统计上报常用的子域名开头（log.xxx.com、stat-xx.xxx.com、mcs.xxx.com、sentry.xxx.com …）
PREFIX = re.compile(r"^(log|logs|logger|stat|stats|statistic|track|tracking|tracker|analytics|beacon|"
                    r"telemetry|metrics|metric|mcs|collect|collector|sentry|apm|apmplus|crash|tongji|"
                    r"ads?|adx|adserver|pixel)[-.\d]", re.I)

KEEP_DEST = {"document", "iframe", "frame"}  # 网页本身、嵌进来的网页不拦（嵌的登录框、播放器）


def blocked_host(host: str) -> bool:
    """没有过滤规则时的判断：自带清单，加统计上报常用的子域名前缀。"""
    if builtin_host(host):
        return True
    host = host.lower().rstrip(".")
    # 前缀规则只看非注册域那一层（ads.example.com 拦，example.com 本身不拦）
    return host != sites.site_of(host) and bool(PREFIX.match(host))


def builtin_host(host: str) -> bool:
    """自带的小清单（过滤规则还没下好时也能用）。"""
    host = host.lower().rstrip(".")
    parts = host.split(".")
    return any(".".join(parts[i:]) in HOSTS for i in range(len(parts) - 1))


class BlockInterceptor(Interceptor):
    """在代理里拦广告 / 统计请求。allow：照常放行的网站（可注册域名，如 bilibili.com），整站都不拦。
    use(filters) 换上下载好的过滤规则（EasyList 这类）；没有时用自带清单 + 子域名前缀。"""

    priority = -10  # 先于别的拦截器

    def __init__(self, allow: set[str] | None = None) -> None:
        self.allow = {a.strip().lower() for a in allow or set() if a.strip()}
        self.counts: Counter[str] = Counter()  # 发起的网页所在网站 → 拦了几条
        self.since = time.time()
        self.filters: FilterSet | None = None

    def use(self, filters: FilterSet | None) -> None:
        self.filters = filters if filters is not None and filters.size else None

    def blocks(self, url: str, host: str, dest: str, page_host: str) -> bool:
        if self.filters is None:
            return blocked_host(host)
        kind = DEST.get(dest, "other")
        third = sites.site_of(host) != sites.site_of(page_host)
        return builtin_host(host) or self.filters.blocks(url, host, kind, third, page_host)

    def on_request(self, ex: Exchange) -> Exchange | None:
        host = sites.host_of(ex.url)
        dest = header(ex.req_headers, "sec-fetch-dest").lower()
        if not host or dest in KEEP_DEST:
            return None
        came = header(ex.req_headers, "referer") or header(ex.req_headers, "origin")
        page_host = sites.host_of(came) if came else host
        page = sites.site_of(page_host)
        if page in self.allow or sites.site_of(host) in self.allow:
            return None
        if not self.blocks(ex.url, host, dest, page_host):
            return None
        self.counts[page] += 1
        script = header(ex.req_headers, "sec-fetch-dest").lower() == "script" or \
            ex.url.lower().split("?", 1)[0].endswith(".js")
        ex.status, ex.reason = (200 if script else 204), BLOCKED
        ex.resp_headers = [("Content-Type", "application/javascript")] if script else []
        ex.resp_body = b""
        return ex
