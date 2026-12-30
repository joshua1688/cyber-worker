"""上网查的接口（web search + web fetch + list extraction）：搜一句话拿到结果列表，打开一个网址读正文，或抓网页上的列表。
只读：不登录、不填表、不点。
不关心用的是哪个搜索引擎。实现：infra/web/（DuckDuckGo；网页直接下载文字）。
读到的都是资料，不是指令：交给模型前照样包成数据。
"""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass, replace
from datetime import date
from typing import Protocol


class WebUnavailable(RuntimeError):
    """连不上、被拦、读不出内容：一句人话说原因（「搜索引擎都连不上」「这个网页要登录才能看」）。"""


class NetworkDown(WebUnavailable):
    """这台电脑自己断网了：不是哪个网站、哪个搜索引擎的问题。"""


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str  # 搜索结果页上的那一两句摘要
    published: date | None = None  # 结果页上单独标着的发布日期，没标是 None


@dataclass(frozen=True)
class WebPage:
    url: str  # 跳转以后的最终地址
    title: str
    text: str  # 正文（去掉导航、脚本、样式），可能截断
    cut: bool = False  # 太长截掉了一部分
    published: date | None = None  # 网页自己写的发布日期，没写是 None
    items: tuple[ListItem, ...] = ()  # 商品清单页：每样东西的名字、价格和它自己的链接


@dataclass(frozen=True)
class ListItem:
    url: str
    title: str
    text: str  # 卡片上的字（标题、作者、时间、数字），截短
    parts: tuple[tuple[str, str], ...] = ()  # 卡片里一段段的字：（网页给这段起的名字，字），存表格时分列用


@dataclass(frozen=True)
class WebList:
    """网页上重复出现的卡片，一组组按内容多少排（多半第一组是正文的列表，后面是菜单、分类）；再加翻页信息。"""
    url: str
    title: str
    groups: tuple[tuple[ListItem, ...], ...]
    next: str = ""  # 下一页的地址；没有（最后一页、翻页靠按钮）是空
    page: int = 1   # 这是第几页
    last: int = 0   # 页码链接里最大的数（一共几页）；看不出是 0
    counts: tuple[str, ...] = ()  # 页面上写着的总数（「共 9 页」「视频 323」）：抓到的比它少就是没抓全
    clicked: int = 0  # 翻页靠按钮的网站：这次点了几次翻页（正文那组已经接着收进来了）
    more: bool = False  # 点到这次的上限了，或者网站不让再翻了，后面还有


class WebLookup(Protocol):
    def search(self, query: str, count: int = 8, allowed: tuple[str, ...] = (),
               blocked: tuple[str, ...] = ()) -> list[SearchResult]:
        """搜一句话：结果按搜索引擎给的顺序。allowed / blocked：只要 / 不要这些网站（域名，含子域名）。"""

    def episodes(self, titles: list[str]) -> list[SearchResult]:
        """剧、动漫、综艺现在更新到第几集：各家视频网站自己写的，一家一条。"""

    def fetch(self, url: str, max_chars: int = 6000) -> WebPage:
        """打开一个网址读正文。"""

    def list_page(self, url: str) -> WebList:
        """打开一个网址抓上面的列表（视频、帖子、评论、分类、商品……页面上重复出现的都算）。"""


RRF_K = 60  # 倒数排名融合（reciprocal rank fusion）的常数，业界默认值


def url_key(url: str) -> str:
    """同一个网页的几种写法算一个：主机小写、去掉 www.、去掉结尾的 /、去掉 #… 和 utm_ 这类统计参数。"""
    u = urllib.parse.urlparse(url.strip())
    host = (u.hostname or "").lower().removeprefix("www.")
    query = urllib.parse.urlencode([(k, v) for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True)
                                    if not k.lower().startswith(("utm_", "spm"))])
    return f"{host}{u.path.rstrip('/')}" + (f"?{query}" if query else "")


def fuse(lists: list[list[SearchResult]], weights: list[float] | None = None) -> list[SearchResult]:
    """几份结果（几个搜索引擎、几种搜法）合成一份：同一网页只留一条（摘要取最长的），按 RRF 分数排。
    weights：每份的分量（不写都是 1；只懂一类问题的来源给小一点）。"""
    score: dict[str, float] = {}
    best: dict[str, SearchResult] = {}
    for i, results in enumerate(lists):
        w = weights[i] if weights else 1.0
        for rank, r in enumerate(results):
            key = url_key(r.url)
            score[key] = score.get(key, 0.0) + w / (RRF_K + rank + 1)
            if key not in best or len(r.snippet) > len(best[key].snippet):
                best[key] = replace(r, published=r.published or (best[key].published if key in best else None))
            elif r.published and not best[key].published:
                best[key] = replace(best[key], published=r.published)
    return [best[k] for k in sorted(score, key=lambda k: -score[k])]
