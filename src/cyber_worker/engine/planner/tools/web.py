"""上网的工具（web_search / web_fetch / web_list）的硬规矩，和核对网址是不是见过的（打开网页、下视频也用）。"""

from __future__ import annotations

import re
import urllib.parse

from cyber_worker.engine.links import complete_links, find_links
from cyber_worker.engine.planner.checks import (
    FETCH_MAX,
    FETCHED,
    LIST_ALL,
    LISTED,
    SEARCH_MAX,
    SEARCHED,
    rule,
)
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import LIST_MAX, QUERIES_MAX

_LIST_HEAD = re.compile(r"^清单 \d+「.*?」（(\S+?)，")  # list_lines 每份清单的标题行：取网址


@rule("web_search")
def _web_search(tool: str, args: dict, s: Situation) -> dict:
    asked = [str(x).strip() for x in [args.get("query"), *(args.get("queries") or [])] if str(x or "").strip()]
    if not asked:
        raise Rejected("web_search 要写 query：要查的东西")
    asked = list(dict.fromkeys(asked))[:QUERIES_MAX]  # 几种搜法一起搜，算一次
    args = {**args, "query": asked[0], "queries": asked}
    if sum(x.startswith(SEARCHED) for x in s.done) >= SEARCH_MAX:
        raise Rejected(f"这件事已经搜了 {SEARCH_MAX} 次：用已经查到的回答，没查到就照实说没查到")
    return args


@rule("web_fetch")
def _web_fetch(tool: str, args: dict, s: Situation) -> dict:
    url = seen_link(str(args.get("url") or "").strip(), _known_text(s))
    if not url.startswith(("http://", "https://")):
        raise Rejected("web_fetch 只能读搜索结果里出现过的、或用户给的网址：先 web_search")
    args = {**args, "url": url}
    if sum(x.startswith(FETCHED) for x in s.done) >= FETCH_MAX:
        raise Rejected(f"这件事已经读了 {FETCH_MAX} 个网页：用已经读到的回答")
    return args


@rule("web_list")
def _web_list(tool: str, args: dict, s: Situation) -> dict:
    url = seen_link(str(args.get("url") or "").strip(), _known_text(s))
    if not url.startswith(("http://", "https://")):
        raise Rejected("web_list 只能抓用户给的、搜到的、或者前面抓到 / 读到的网址（照原样复制）")
    if sum(x.startswith(LISTED) for x in s.done) >= LIST_MAX:
        raise Rejected(f"这件事已经抓了 {LIST_MAX} 次列表：用已经抓到的回答，要更多先问用户")
    try:
        pages = int(args.get("pages") or 1)
    except (TypeError, ValueError):
        pages = 1
    return {**args, "url": url, "pages": LIST_ALL if pages < 0 else max(1, min(pages, LIST_ALL))}


def _known_text(s: Situation) -> str:
    """这件事里见过的字（用户的话、做过的事、之前的对话、最近抓的清单），网址补全了：核对要打开的网址是不是见过的。"""
    return complete_links(" ".join([s.task, *s.steers, *s.done, *(u for u, _ in s.history), *(a for _, a in s.history),
                                    *s.lists]))


def _listed_again(s: Situation) -> str:
    """用户这次的话（和补充）里有一个之前抓过清单的网址：返回它，没有返回空。"""
    said = {_canon(x) for t in (s.task, *s.steers) for _, _, x in find_links(complete_links(t))}
    for line in s.lists:
        m = _LIST_HEAD.match(line)
        if m and _canon(m.group(1)) in said:
            return m.group(1)
    return ""


def _canon(url: str) -> str:
    """网址的统一写法：百分号编码还原、主机名小写、去掉末尾的 /（中文和 %e9%a6… 两种写法算同一个）。"""
    u = urllib.parse.urlsplit(urllib.parse.unquote(url.strip()))
    return urllib.parse.urlunsplit(u._replace(netloc=u.netloc.lower())).rstrip("/")


def _escape_typo(a: str, b: str) -> bool:
    """两个网址只在百分号编码里有几个字符不一样（%e5%85%8b 抄成 %e5%85%8c）：模型抄长编码抄错了，不是另一个网址。"""
    if a == b or len(a) != len(b):
        return False
    inside = lambda u, i: any(u[j] == "%" for j in range(max(0, i - 2), i + 1))  # noqa: E731 —— 第 i 个字符在 %XX 里
    diff = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
    return bool(diff) and all(inside(a, i) and inside(b, i) and a[i] != "%" for i in diff)


def seen_link(url: str, known: str) -> str:
    """url 在这件事里见过就返回见过的原样（写法不同、编码抄错一个字也认，换成原样）；没见过是空。"""
    if not url:
        return ""
    if url in known:
        return url
    links = [x for _, _, x in find_links(known)]
    want = _canon(url)
    same = [x for x in links if _canon(x) == want]
    if same:
        return same[0]
    near = {x for x in links if _escape_typo(x.lower(), url.lower())}
    return near.pop() if len(near) == 1 else ""


def _check_link_copied(tool: str, args: dict, s: Situation) -> dict:
    """打开的网址是见过的那个、只是写法不同或编码抄错了一个字：换成见过的原样（这条不靠模型自觉）。"""
    key = "url" if args.get("url") else "target" if tool == "open" else ""
    url = str(args.get(key) or "").strip() if key else ""
    if "://" not in url:
        return args
    right = seen_link(url, _known_text(s))
    return {**args, key: right} if right and right != url else args
