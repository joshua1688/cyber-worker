"""用户要每样都给链接、价格时逐条看：哪条缺了，哪两条给了同一个链接（至少有一条的链接不是它的）。

只看编了号的条目里写明是「链接」的那一行：几条都引同一篇文章当出处是正常的，不算。
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from urllib.parse import urlsplit

from cyber_worker.engine.links import find_links
from cyber_worker.engine.voice.list_check import asked

_ASKS = re.compile(r"链接|网址")
_ITEM = re.compile(r"^\s*(?:#{1,6}\s+|\*\*|[-*]\s+)*(\d{1,2})\s*[.、．)）]\s*(.+?)\s*$")
_LABEL = re.compile(r"链接|网址|购买|下单")
_ASKS_LINK = re.compile(r"(?:链接|网址)(?!里|中|的|上|打不开)")   # 「这个链接里的 5 个」是他给的，不是他要的
_ASKS_PRICE = re.compile(r"价格|价钱|多少钱|售价|报价")
_PRICE = re.compile(r"[¥￥]\s*\d|\d\s*(?:元|块)|免费|\$\s*\d")
_NONE = r"(?:没有?|未|无|暂无|查不到|找不到)[^，。；\n]{0,8}"
_COUNT = re.compile(r"(?:\d{1,2}|[两三四五六七八九十])\s*[个条款种件样家](?!字|月|小时|人|星期)")
# 光看网址就知道不是某一件东西的商品页（看不出来的再比标题）：首页、搜索、列表、品牌页、文章、视频
_ITEM_PAGE = re.compile(r"/(?:item|items|detail|offer|goods|dp|sku)(?:[/.?]|$)|[?&](?:id|sku|itemid)=\d", re.I)
_OTHER_PAGE = re.compile(r"/(?:search|s|list|lists|category|categories|catalog|collections|brand|brands|tag|top|market|webshop|"
                         r"article|articles|a|news|blog|discover|question|questions|faq|ask|video|rain|dy|w|topic|activity[^/]*)"
                         r"(?:[/.?]|$)", re.I)
_READING = re.compile(r"^(?:post|blog|news|s|search|top)\.|"
                      r"(?:^|\.)(?:bilibili|zhihu|toutiao|xiaohongshu|douyin|weibo|youtube|v2ex)\.", re.I)
ALIKE = 0.25  # 网页标题里有名字这么多的字，才算讲的是这件东西
REACH = 30  # 要的几样写在「几个」后面这么近，才是每个都要的
_ENDS = re.compile(r"\s*(?:#{1,6}\s|-{3,}\s*$|\*\*(?:总结|小结|结论|说明|注意))")


def shared(request: str, answer: str) -> list[str]:
    """每组给了同一个链接的条目一句话。"""
    if not _ASKS.search(request):
        return []
    owners: dict[str, dict[str, None]] = {}
    item = ""
    for line in answer.splitlines():
        if m := _ITEM.match(line):
            item = f"第 {m.group(1)} 条「{m.group(2).strip('*# ')[:30]}」"
        elif re.match(r"\s*#{1,6}\s", line):  # 换了一节：后面的不算上一条的
            item = ""
        if item and _LABEL.search(line):
            for _, _, url in find_links(line):
                owners.setdefault(url.rstrip("/"), {})[item] = None
    return [f"{'、'.join(who)}给的是同一个链接 {url}" for url, who in owners.items() if len(who) > 1]


def _items(answer: str) -> list[list[tuple[str, str]]]:
    """每一串编了号的条目（编号回到 1 = 新的一串）：（第几条什么，这一条的全文）。后面的总结、另起的一节不算在最后一条里。"""
    out: list[list[tuple[str, str]]] = []
    open_ = False
    for line in answer.splitlines():
        if m := _ITEM.match(line):
            if m[1] == "1" or not out:
                out.append([])
            out[-1].append((f"第 {m[1]} 条「{m[2].strip('*# ')[:30]}」", line))
            open_ = True
        elif _ENDS.match(line):
            open_ = False
        elif open_:
            name, body = out[-1][-1]
            out[-1][-1] = (name, f"{body}\n{line}")
    return out


def is_item_page(url: str) -> bool:
    """像不像一件东西自己的商品页；看不出来的当是。"""
    at = urlsplit(url)
    if _READING.search(at.hostname or ""):
        return False
    path = f"{at.path}?{at.query}"
    if _ITEM_PAGE.search(path):
        return True
    parts = [p for p in at.path.split("/") if p]
    home = not at.query and len(parts) <= 2 and all(re.fullmatch(r"[a-z]{2}(?:[-_][a-z]{2})?", p, re.I) for p in parts)
    return not home and not _OTHER_PAGE.search(path)


def _pairs(text: str) -> set[str]:
    bare = re.sub(r"[\W_]+", "", text).lower()
    return {bare[i:i + 2] for i in range(len(bare) - 1)}


def _about(name: str, url: str, titles: Mapping[str, str]) -> bool:
    """查到这个网址时看到的标题，讲的是不是这件东西；没见过的网址看不出来，当是。"""
    title, want = titles.get(url.rstrip("/")), _pairs(name)
    return not title or not want or len(want & _pairs(title)) >= ALIKE * len(want)


def lacking(request: str, answer: str, titles: Mapping[str, str] = MappingProxyType({})) -> list[str]:
    """用户要几个、每个都要链接或价格：哪条没给、也没说没查到，每条一句。
    两样都要的是在挑东西买：链接得是那件东西自己的商品页。
    titles：这次查到的网址各是什么标题。"""
    many = asked(request)
    # 比用户要的还多的一串是别的东西（「再列 10 个该问的问题」）
    items = [x for run in _items(answer) if 2 <= len(run) <= many for x in run]
    if not items or not (count := _COUNT.search(request)):
        return []
    each = request[count.end():count.end() + REACH]
    no_price = re.compile(rf"{_NONE}(?:价|报价)|价[^，。；\n]{{0,6}}{_NONE}")
    no_link = re.compile(rf"{_NONE}(?:链接|网址)|链接[^，。；\n]{{0,4}}{_NONE}")
    buying = _ASKS_PRICE.search(each) and _ASKS_LINK.search(each)
    out = []
    for name, body in items:
        found = [url for _, _, url in find_links(body)]
        if buying and found and not no_link.search(body) and not any(
                is_item_page(u) and _about(re.sub(r"^第 \d+ 条", "", name), u, titles) for u in found):
            out.append(f"{name}的链接不是它自己的商品页（{found[0]}）")
        need = [what for what, asks, has in (
            ("价格", _ASKS_PRICE, _PRICE.search(body) or no_price.search(body)),
            ("链接", _ASKS_LINK, found or no_link.search(body)),
        ) if asks.search(each) and not has]
        if need:
            out.append(f"{name}没给{'和'.join(need)}")
    return out
