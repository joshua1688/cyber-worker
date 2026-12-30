"""上网的工具（web_search / web_fetch / web_list）的硬规矩，和核对网址是不是见过的（打开网页、下视频也用）。"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable

from rapidfuzz.distance import Levenshtein

from cyber_worker.engine.episodes import TITLES_MAX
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
from cyber_worker.engine.planner.tools import LIST_MAX, PAGES_AT_ONCE, QUERIES_MAX

_EMPTY = re.compile(r"」 失败：|：一条结果都没有")  # 没搜成的，可以原样再搜
LIST_HEAD = re.compile(r"^清单 \d+「.*?」（(\S+?)，")  # list_lines 每份清单的标题行：取网址


REHASHED = ("\n这几个词已经换着说法搜了几轮，再搜多半还是这些：上面有对得上的就打开细看；"
            "要登录、要在软件里才看得到的，直接去那里看（要登录就先问用户）；都没有就照实说没查到")
_WHEN = re.compile(r"(?:20\d\d\s*年?)?\s*(?:\d{1,2}\s*月)?\s*(?:\d{1,2}\s*[日号])?")
ROUNDS_BEFORE = 2   # 之前搜过这么多轮才提醒：头两轮换说法是正常的


def _pairs(query: str) -> set[str]:
    """两个字两个字地拆开，日期不算：每个词都带着今天的日期，不代表搜的是同一样。"""
    return {w[i:i + 2] for w in _WHEN.sub(" ", query).split() for i in range(max(1, len(w) - 1))}


def rehashed(queries: Iterable[str], done: Iterable[str]) -> str:
    """这一轮的词多半是前面几轮搜过的词换个顺序、重新拼一遍：提醒别再搜了。不是就空。"""
    worked = [x for x in done if x.startswith(SEARCHED) and " 失败：" not in x[:600]]
    rounds = [x[len(SEARCHED):].split("」：")[0].split("」「") for x in worked]
    if len(rounds) < ROUNDS_BEFORE:
        return ""
    before = [_pairs(q) for r in rounds for q in r]
    seen = set().union(*before)
    now = [p for q in queries if (p := _pairs(q))]
    again = [p for p in now if p <= seen and any(len(p & b) >= 0.7 * len(p) for b in before)]
    return REHASHED if now and len(again) * 2 >= len(now) else ""


@rule("web_search")
def _web_search(tool: str, args: dict, s: Situation) -> dict:
    asked = [str(x).strip() for x in [args.get("query"), *(args.get("queries") or [])] if str(x or "").strip()]
    if not asked:
        raise Rejected("web_search 要写 query：要查的东西")
    asked = list(dict.fromkeys(asked))[:QUERIES_MAX]  # 几种搜法一起搜，算一次
    before = {q for x in s.done if x.startswith(SEARCHED) and _EMPTY.search(x[:600]) is None
              for q in x[len(SEARCHED):].split("」：")[0].split("」「")}
    if not (left := [q for q in asked if q not in before]):
        raise Rejected("这几个词刚才一字不差地搜过，结果就在上面，再搜还是那些：用 web_fetch 打开最对得上的几条细看，"
                       "或者换个说法、换个去处再搜")
    asked = left
    args = {**args, "query": asked[0], "queries": asked}
    if isinstance(shows := args.get("shows"), list):
        args["shows"] = list(dict.fromkeys(t for x in shows if (t := str(x).strip().strip("《》"))))[:TITLES_MAX]
    if sum(x.startswith(SEARCHED) for x in s.done) >= SEARCH_MAX:
        raise Rejected(f"这件事已经搜了 {SEARCH_MAX} 次：用已经查到的回答，没查到就照实说没查到")
    return args


@rule("web_fetch")
def _web_fetch(tool: str, args: dict, s: Situation) -> dict:
    many = args.get("urls")
    many = many if isinstance(many, list) else []
    asked = [str(x).strip() for x in [args.get("url"), *many] if str(x or "").strip()]
    known = known_text(s)
    urls = [u for x in dict.fromkeys(asked)
            if (u := seen_link(x, known) or (x if plain_address(x) else "")).startswith(("http://", "https://"))]
    if not urls:  # 几个里有读不了的：读能读的那些
        raise Rejected("web_fetch 能读搜到的、用户给的网址，和你确实知道的公开网页（https、不带 ? 参数）；这个先 web_search")
    left = FETCH_MAX - sum(x.startswith(FETCHED) for x in s.done)
    urls = urls[:max(0, min(PAGES_AT_ONCE, left))]
    args = {**{k: v for k, v in args.items() if k != "urls"}, "url": urls[0] if urls else ""}
    if len(urls) > 1:
        args["urls"] = urls
    if left <= 0:
        raise Rejected(f"这件事已经读了 {FETCH_MAX} 个网页：用已经读到的回答")
    return args


@rule("web_list")
def _web_list(tool: str, args: dict, s: Situation) -> dict:
    url = seen_link(str(args.get("url") or "").strip(), known_text(s))
    if not url.startswith(("http://", "https://")):
        raise Rejected("web_list 只能抓用户给的、搜到的、或者前面抓到 / 读到的网址（照原样复制）")
    if sum(x.startswith(LISTED) for x in s.done) >= LIST_MAX:
        raise Rejected(f"这件事已经抓了 {LIST_MAX} 次列表：用已经抓到的回答，要更多先问用户")
    try:
        pages = int(args.get("pages") or 1)
    except (TypeError, ValueError):
        pages = 1
    return {**args, "url": url, "pages": LIST_ALL if pages < 0 else max(1, min(pages, LIST_ALL))}


SEGMENT_MAX = 60  # 没见过的网址里一段最多这么长：再长的多半不是记得的网址，是往里塞了东西
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}")
_PRIVATE = re.compile(r"\d{7,}|@|%40")  # 像电话、证件号、邮箱的
_INSIDE = (".local", ".lan", ".internal", ".home", ".localhost", ".arpa")


def plain_address(url: str) -> bool:
    """没见过、但能直接在后台读的网址：公开网站上的一页。带参数、账号、端口的不行（能把用户的内容带出去），
    本机、局域网、写成 IP 的也不行。"""
    try:
        u = urllib.parse.urlsplit(url)  # 写坏的网址这里就抛
        host, extra = (u.hostname or "").lower(), u.port or u.username or u.password
    except ValueError:
        return False
    if u.scheme != "https" or extra or "?" in url or "#" in url:
        return False
    return (bool(_HOST.fullmatch(host))
            and not host.endswith(_INSIDE) and not _PRIVATE.search(u.path)
            and all(len(p) <= SEGMENT_MAX for p in u.path.split("/")))


def known_text(s: Situation) -> str:
    """这件事里见过的字（用户的话、做过的事、之前的对话、最近抓的清单、加载的技能说明），网址补全了：核对要打开的网址是不是见过的。"""
    return complete_links(" ".join([s.task, *s.steers, *s.done, *(u for u, _ in s.history), *(a for _, a in s.history),
                                    *s.lists, *s.skills]))


def listed_again(s: Situation) -> str:
    """用户这次的话（和补充）里有一个之前抓过清单的网址：返回它，没有返回空。"""
    said = {canon(x) for t in (s.task, *s.steers) for _, _, x in find_links(complete_links(t))}
    for line in s.lists:
        m = LIST_HEAD.match(line)
        if m and canon(m.group(1)) in said:
            return m.group(1)
    return ""


def canon(url: str) -> str:
    """网址的统一写法：百分号编码还原、主机名小写、去掉末尾的 /（中文和 %e9%a6… 两种写法算同一个）。"""
    u = urllib.parse.urlsplit(urllib.parse.unquote(url.strip()))
    return urllib.parse.urlunsplit(u._replace(netloc=u.netloc.lower())).rstrip("/")


def escape_typo(a: str, b: str) -> bool:
    """两个网址只在百分号编码里有几个字符不一样（%e5%85%8b 抄成 %e5%85%8c）：模型抄长编码抄错了，不是另一个网址。"""
    if a == b or len(a) != len(b):
        return False
    inside = lambda u, i: any(u[j] == "%" for j in range(max(0, i - 2), i + 1))  # noqa: E731 —— 第 i 个字符在 %XX 里
    diff = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
    return bool(diff) and all(inside(a, i) and inside(b, i) and a[i] != "%" for i in diff)


SLUG_MIN = 12   # 这么长的一段（拼音、英文单词连起来的）才算抄错，短的多半就是另一个
TYPO_MAX = 2    # 最多差几个字母
_ID = re.compile(r"^(?=.*[A-Za-z])(?=.*[A-Z\d])[A-Za-z\d_-]{6,}(?:\.\w+)?$")


def slug_typo(a: str, b: str) -> bool:
    """两个网址只有一段长单词差一两个字母、其余都一样，其中还有一段是编号：编号相同就是同一页，是模型抄错了单词。
    数字不一样的不算（第 1 集和第 2 集）。"""
    x, y = urllib.parse.urlsplit(a), urllib.parse.urlsplit(b)
    if (x.scheme, x.netloc.lower(), x.query) != (y.scheme, y.netloc.lower(), y.query):
        return False
    xs, ys = x.path.split("/"), y.path.split("/")
    if len(xs) != len(ys):
        return False
    diff = [(p, q) for p, q in zip(xs, ys, strict=True) if p != q]
    if len(diff) != 1 or not any(p == q and _ID.match(p) for p, q in zip(xs, ys, strict=True)):
        return False
    p, q = diff[0]
    return (min(len(p), len(q)) >= SLUG_MIN and re.sub(r"\D", "", p) == re.sub(r"\D", "", q)
            and Levenshtein.distance(p, q) <= TYPO_MAX)


def seen_link(url: str, known: str) -> str:
    """url 在这件事里见过就返回见过的原样（写法不同、编码、单词抄错一个字也认，换成原样）；没见过是空。"""
    if not url:
        return ""
    if url in known:
        return url
    links = [x for _, _, x in find_links(known)]
    want = canon(url)
    same = [x for x in links if canon(x) == want]
    if same:
        return same[0]
    near = {x for x in links if escape_typo(x.lower(), url.lower()) or slug_typo(x, url)}
    return near.pop() if len(near) == 1 else ""


def check_link_copied(tool: str, args: dict, s: Situation) -> dict:
    """打开的网址是见过的那个、只是写法不同或编码抄错了一个字：换成见过的原样（这条不靠模型自觉）。"""
    key = "url" if args.get("url") else "target" if tool == "open" else ""
    url = str(args.get(key) or "").strip() if key else ""
    if "://" not in url:
        return args
    screen = complete_links("\n".join(text for _, text in s.screen))  # 地址栏里的也是见过的
    right = seen_link(url, f"{known_text(s)}\n{screen}")
    return {**args, key: right} if right and right != url else args
