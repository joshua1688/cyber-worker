"""搜索时顺手把排在前面的几页打开（search with page content）：摘要只有几十个字，常常要再开一轮去读原文，
而多一轮模型就要重新想二十几秒。几页同时读，只等一小会儿；读不成的照旧给摘要，并写明读不了，省得再去试。"""
from __future__ import annotations

import re
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

from cyber_worker.engine import passages
from cyber_worker.engine.ports.web import SearchResult, WebPage, WebUnavailable

PAGES = 10       # 打开前几条：一次搜好几个词时每个词都分得到
SECONDS = 2.5    # 最多一起等多久，没读完的不等
ROOM = 500       # 每页交回多少字
RULES_ROOM = 4000  # 规定的原文交回多少字：条款一条条列着，漏一条就会信转载的说法
READ = 40000     # 每页最多读多少字
_OFFICIAL = re.compile(r"^https?://[^/]*(?:\.gov\.cn|\.12306\.cn)(?:[:/]|$)")
_RULES = re.compile(r"目录|规定|办法|条例|通知|标准|公告|细则|须知|规则|收费|政策")
_CLOSED = re.compile(r"404|403|401|人机验证")  # 换后台网页窗口也一样读不了；靠脚本显示的不算，web_fetch 能读


def look(web: Any, results: Sequence[SearchResult], seconds: float = SECONDS) -> dict[str, WebPage | WebUnavailable]:
    """网址 → 读到的网页，或者读不了的原因；没等到的不在里面。"""
    peek = getattr(web, "peek", None)
    if peek is None or not results:
        return {}

    def one(url: str) -> WebPage | WebUnavailable:
        try:
            return peek(url, max_chars=READ)
        except WebUnavailable as e:
            return e
    pool = ThreadPoolExecutor(PAGES, thread_name_prefix="search-peek")
    try:
        asked = {r.url: pool.submit(one, r.url) for r in results[:PAGES]}
        end = time.monotonic() + seconds
        wait(asked.values(), timeout=max(0.0, end - time.monotonic()))
        return {url: f.result() for url, f in asked.items() if f.done() and f.exception() is None}
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


# 搜的是规定、收费、待遇这类：转载的常写错条件和数字，另搜一路只看主管部门的网站
_RULE_TALK = re.compile(r"规定|政策|条例|法规|收费标准|标准(?!版|间)|处罚|罚款|津贴|补贴|补偿|公积金|社保|医保|个税|退票|签证|"
                        r"禁止|限制携带|放假")
OFFICIAL_SITES = ("gov.cn", "12306.cn")
OFFICIAL_KEPT = 2  # 这一路最多留几条


def official_query(queries: Sequence[str]) -> str:
    """一起搜的几个词里第一个问规定的；没有是空的。"""
    return next((q for q in queries if _RULE_TALK.search(q)), "")


def with_official(results: Sequence[SearchResult], official: Sequence[SearchResult]) -> list[SearchResult]:
    """主管部门的那几条排到最前（同一篇各地转发的只留一条），别的顺序不变。"""
    first = list({r.title[:12]: r for r in reversed(official)}.values())[::-1][:OFFICIAL_KEPT]
    urls = {r.url for r in first}
    return [*first, *(r for r in results if r.url not in urls)]


def rules(results: Sequence[SearchResult], pages: dict[str, WebPage | WebUnavailable]) -> str:
    """打开了的结果里，排最前的那份主管部门规定原文：回它的网址，没有是空的。"""
    return next((r.url for r in results if _OFFICIAL.match(r.url) and _RULES.search(r.title)
                 and isinstance(pages.get(r.url), WebPage)), "")


def passage(page: WebPage, snippet: str, queries: Sequence[str], room: int = ROOM) -> str:
    """这一页里和要查的最相关的几段；还不如摘要对题（多半是首页、分类页）就是空的。
    一起搜了几个词的，按这一页最对得上的那个词挑：混在一起挑，每样都沾一点、哪样都不全。"""
    about = set(passages.units(f"{page.title} {snippet}"))
    want = max(queries, key=lambda q: len(about & set(passages.units(q))) / (len(set(passages.units(q))) or 1))
    text, _ = passages.pick(page.text, want, room)
    query = set(passages.units(want))
    hit, had = len(query & set(passages.units(text))), len(query & set(passages.units(snippet)))
    return text[:room * 2] if hit and hit >= had else ""


def closed(got: WebPage | WebUnavailable | None) -> bool:
    """这一页再去读也读不了。"""
    return isinstance(got, WebUnavailable) and bool(_CLOSED.search(str(got)))
