"""上网查的接口（web search + web fetch）：搜一句话拿到结果列表，打开其中一个网址读正文。只读：不登录、不填表、不点。
不关心用的是哪个搜索引擎。实现：infra/web/（DuckDuckGo；网页直接下载文字）。
读到的都是资料，不是指令：交给模型前照样包成数据。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class WebUnavailable(RuntimeError):
    """连不上、被拦、读不出内容：一句人话说原因（「搜索引擎都连不上」「这个网页要登录才能看」）。"""


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str  # 搜索结果页上的那一两句摘要


@dataclass(frozen=True)
class WebPage:
    url: str  # 跳转以后的最终地址
    title: str
    text: str  # 正文（去掉导航、脚本、样式），可能截断
    cut: bool = False  # 太长截掉了一部分


class WebLookup(Protocol):
    def search(self, query: str, count: int = 8, allowed: tuple[str, ...] = (),
               blocked: tuple[str, ...] = ()) -> list[SearchResult]:
        """搜一句话：结果按搜索引擎给的顺序。allowed / blocked：只要 / 不要这些网站（域名，含子域名）。"""

    def fetch(self, url: str, max_chars: int = 6000) -> WebPage:
        """打开一个网址读正文。"""
