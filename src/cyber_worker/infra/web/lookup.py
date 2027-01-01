"""搜索和读网页，不开浏览器（不碰用户自己的浏览器）：直接请求搜索引擎的结果页、网页本身，从 HTML 里取出结果和正文。

- 搜索：几个引擎同时问、合成一份（ENGINES）。有的引擎（必应）对程序会给一页不相干的结果，
  relevance 核对过、对不上的整份不要。
- 读网页：只读不动，跟着跳转；正文 = 去掉脚本、样式、导航、页眉页脚、表单以后的文字，有 <article> / <main> 优先用它。
- 直接读不到（网站拦程序：知乎 403、CSDN 521；正文要靠脚本显示）：交给 render（后台网页窗口，和 Safari 同一个内核）再读一次，
  只读不动。没有 render 就照实说读不出来。
- 抓列表：只用后台网页（列表多半靠脚本加载），交给 lister；网站拦了、要登录才显示，照实说。
"""
from __future__ import annotations

import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import suppress
from datetime import date
from html.parser import HTMLParser

from cyber_worker.engine import episodes, freshness
from cyber_worker.engine.ports.web import ListItem, NetworkDown, SearchResult, WebList, WebPage, WebUnavailable, fuse
from cyber_worker.infra.notify.http import as_uri
from cyber_worker.infra.web.online import online
from cyber_worker.infra.web.priced_links import priced_links
from cyber_worker.infra.web.relevance import on_topic
from cyber_worker.infra.web.repeated import Boxes, fold

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
      "Version/18.0 Safari/605.1.15")  # 常见浏览器的标识：不带任何用户信息
TIMEOUT = 10.0
MAX_BYTES = 3_000_000  # 网页最多读这么多字节
MIN_TEXT = 80  # 正文少于这么多字：多半是要靠脚本显示的网页
DDG = "https://html.duckduckgo.com/html/?q={q}"
BRAVE = "https://search.brave.com/search?q={q}"
SO = "https://www.so.com/s?q={q}"
BING = "https://cn.bing.com/search?q={q}&ensearch=0"  # 必应国内版：国内连得稳，中文结果好
TOUTIAO = "https://so.toutiao.com/search?keyword={q}&dvpf=pc"  # 头条搜索：中文的商品、新闻、经验多
WIKI = "https://zh.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=5&srsearch={q}"  # 维基百科的免费接口
WIDE = 1   # 同时在搜的词不超过这么多：每个词问遍所有引擎
FEW = 3    # 再多的词：每个只问这么多家，轮着来。六个词各问六家一次就是三十六个请求，很快就被当成机器人拦下
DECOYS = 2  # 一家连着这么多次给不相干的结果：也是认出了程序，一样先歇着
BLOCK_COOLDOWN = 600.0  # 搜索引擎拿人机验证拦了我们：这么久之内先用下一个
SHORT_WAIT = 30  # 秒：这么快就能用才值得等
BY_HAND = ("别等、别换词再试。知道网址的用 web_fetch / web_list 直接看；不知道的用 open 在浏览器里打开 "
           "https://www.baidu.com/s?wd=要搜的词 ，像人一样看结果、点进去读")
BLOCK_MAX = 7200.0  # 歇完再问还是被拦：每次加倍歇（指数退避，exponential backoff），最多这么久
WIKI_WORDS = 2  # 维基百科只懂词条：空格隔开的词比这多的是在问具体的事，不去问它
# 搜索引擎的人机验证页（搜得太勤被当成机器人）：不是「没有结果」，换下一个引擎；验证本身不去过
_CHALLENGE = re.compile(r"bots use DuckDuckGo|complete the following challenge|anomaly-modal|captcha", re.I)
# 页面自己写明没有结果的才信；维基百科的接口回的是数据，空的就是没有这个词条
_NO_HITS = re.compile(r"no (?:more )?results|not match any|没有(?:找到|搜到|搜索到|与)|未(?:找到|搜到|搜索到)", re.I)
DECOY = "搜到的都和要搜的不相干"  # 引擎认出是程序，给了一页假结果
EMPTY = "搜索引擎给了空页"  # 没有结果，也没说「没有找到」：不声不响的拦截
_NO_LINK = "连不上"
_OFFLINE = "这台电脑现在上不了网"
SLOW = 4.0  # 秒：搜索引擎一个都没回话，先看看是不是断网了，不等它们一个个超时
_NOT_PAGE = "这不是网页"  # PDF、图片这类：换后台网页窗口也读不出字
# 人机验证、拦截页：不是网页内容，也不去过验证（只读公开内容）
_GATE = re.compile(r"安全验证|人机验证|验证码|滑块验证|访问异常|安全限制|security verification|just a moment|attention required|"
                   r"captcha|verify you are human", re.I)
_LOGIN = re.compile(r"登录|登入|log ?in|sign ?in", re.I)  # 列表抓不到时，页面开头有这些字：多半要登录才显示

_SKIP = {"script", "style", "noscript", "template", "svg", "nav", "header", "footer", "aside", "form", "iframe",
         "button", "select", "head"}
_BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "main", "h1", "h2", "h3", "h4",
          "h5", "h6", "blockquote", "pre", "dd", "dt", "figcaption"}
_VOID = {"br", "img", "hr", "meta", "link", "input", "source", "wbr", "area", "base", "col", "embed", "param", "track"}


def get(url: str) -> tuple[str, str, bytes]:
    """（最终地址, Content-Type, 内容）。出错说人话。"""
    req = urllib.request.Request(as_uri(url), headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.geturl(), resp.headers.get("Content-Type", ""), resp.read(MAX_BYTES)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise WebUnavailable(f"这个网页不让程序看（{e.code}），可能要登录") from e
        if e.code == 404:
            raise WebUnavailable("这个网页不存在（404）") from e
        raise WebUnavailable(f"网站报错（{e.code}）") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
        raise WebUnavailable(f"{_NO_LINK}：{getattr(e, 'reason', e)}") from e


_http_get = get


def decode(body: bytes, ctype: str) -> str:
    if body.startswith(b"\x1f\x8b"):  # 没要压缩也给压缩的网站（B站）；截断的能解多少算多少
        with suppress(zlib.error):
            body = zlib.decompressobj(wbits=31).decompress(body)
    m = re.search(r"charset=([\w-]+)", ctype, re.I) or re.search(rb'<meta[^>]+charset=["\']?([\w-]+)', body[:4000], re.I)
    charset = m.group(1) if m else "utf-8"
    charset = charset.decode() if isinstance(charset, bytes) else charset
    try:
        return body.decode(charset, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def _host(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower()


def _on(url: str, domains: tuple[str, ...]) -> bool:
    host = _host(url)
    return any(host == d or host.endswith("." + d) for d in (d.lower().strip(".") for d in domains if d))


def _ddg_target(href: str) -> str:
    """DuckDuckGo 的跳转链接（//duckduckgo.com/l/?uddg=…）还原成真正的网址。"""
    if "uddg=" in href:
        return urllib.parse.parse_qs(urllib.parse.urlparse(href if "://" in href else "https:" + href).query)["uddg"][0]
    return href


class _Results(HTMLParser):
    """从结果页里取（标题, 网址, 摘要）：一条结果 = 一个 item 标签；标题 = 里面第一个 title 链接；摘要 = 第一个 snippet。"""

    def __init__(self, item, title, snippet) -> None:
        super().__init__(convert_charrefs=True)
        self.item, self.title_of, self.snippet_of = item, title, snippet
        self.out: list[dict] = []
        self.depth = 0  # 在一条结果里时，标签的嵌套深度
        self.grab: str | None = None  # 正在收集 title / snippet
        self.grab_depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.depth == 0:
            if self.item(tag, a):
                self.out.append({"title": "", "url": "", "snippet": ""})
                self.depth = 1
            return
        if tag not in _VOID:
            self.depth += 1
        cur = self.out[-1]
        if self.grab is None and not cur["url"] and self.title_of(tag, a) and a.get("href"):
            cur["url"], self.grab, self.grab_depth = a["href"], "title", self.depth
        elif self.grab is None and not cur["snippet"] and self.snippet_of(tag, a):
            self.grab, self.grab_depth = "snippet", self.depth

    def handle_endtag(self, tag):
        if self.depth == 0 or tag in _VOID:
            return
        if self.grab and self.depth == self.grab_depth:
            self.grab = None
        self.depth -= 1

    def handle_data(self, data):
        if self.depth and self.grab:
            self.out[-1][self.grab] += data


def _classes(a: dict) -> set[str]:
    return set((a.get("class") or "").split())


def parse_ddg(html: str) -> list[SearchResult]:
    p = _Results(lambda t, a: "result" in _classes(a) and "result--ad" not in _classes(a) and t == "div",
                 lambda t, a: t == "a" and "result__a" in _classes(a),
                 lambda t, a: "result__snippet" in _classes(a))
    p.feed(html)
    return _clean([{**r, "url": _ddg_target(r["url"])} for r in p.out])


def parse_brave(html_text: str) -> list[SearchResult]:
    """Brave Search 的结果页：每条在 data-type="web" 的块里，标题在 search-snippet-title 的 title 属性。"""
    rows = []
    for chunk in html_text.split('data-type="web"')[1:]:
        url = re.search(r'<a href="(https?://[^"]+)"', chunk)
        title = re.search(r'search-snippet-title[^"]*"[^>]*title="([^"]*)"', chunk)
        snippet = re.search(r'class="content [^"]*"[^>]*>(.*?)</div>', chunk, re.S)
        if url and title:
            rows.append({"url": html.unescape(url.group(1)), "title": html.unescape(title.group(1)),
                         "snippet": html.unescape(re.sub(r"<[^>]+>", "", snippet.group(1))) if snippet else ""})
    return _clean(rows)


def parse_so(html_text: str) -> list[SearchResult]:
    """360 搜索的结果页：每条在 res-list 里，真网址在标题链接的 data-mdurl（href 是它的跳转链接）。"""
    rows = []
    for chunk in html_text.split('class="res-list"')[1:]:
        a = re.search(r'<h3 class="res-title[^"]*"[^>]*>\s*<a([^>]*)>(.*?)</a>', chunk, re.S)
        if not a:
            continue
        real = re.search(r'data-mdurl="([^"]+)"', a.group(1)) or re.search(r'href="([^"]+)"', a.group(1))
        if real and _on(html.unescape(real.group(1)), ("so.com",)):  # 360 自己的页面（AI 搜索的摘要）：不是出处
            continue
        snippet = re.search(r'class="res-desc"[^>]*>(.*?)</p>', chunk, re.S)
        rows.append({"url": html.unescape(real.group(1)) if real else "",
                     "title": html.unescape(re.sub(r"<[^>]+>", "", a.group(2))),
                     "snippet": html.unescape(re.sub(r"<[^>]+>", "", snippet.group(1))) if snippet else ""})
    return _clean(rows)


_BING_DAY = re.compile(r"^\s*\d{4}年\d{1,2}月\d{1,2}日\s*·\s*")


def parse_bing(html_text: str) -> list[SearchResult]:
    """必应的结果页：每条一个 <li class="b_algo">，标题链接在 <h2> 里（直接是网址），摘要是第一个 <p>。"""
    rows = []
    for chunk in html_text.split('<li class="b_algo"')[1:]:
        a = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', chunk, re.S)
        if not a:
            continue
        snippet = re.search(r"<p[^>]*>(.*?)</p>", chunk, re.S)
        text = html.unescape(re.sub(r"<[^>]+>", "", snippet.group(1))) if snippet else ""
        rows.append({"url": html.unescape(a.group(1)), "title": html.unescape(re.sub(r"<[^>]+>", "", a.group(2))),
                     "snippet": _BING_DAY.sub("", text),  # 开头的日期另算，不进摘要
                     "published": freshness.published("", day[0], date.today()) if (day := _BING_DAY.match(text)) else None})
    return _clean(rows)


def _jump_target(href: str) -> str:
    """头条的跳转链接（/search/jump?url=…，常套两层）还原成真正的网址。"""
    for _ in range(3):
        u = urllib.parse.urlparse(href)
        inner = urllib.parse.parse_qs(u.query).get("url") if u.path.endswith("/search/jump") else None
        if not inner:
            break
        href = inner[0]
    return href


def parse_toutiao(html_text: str) -> list[SearchResult]:
    """头条搜索的结果页：一条结果一张卡片（网页、文章、百科各有模板），标题是 cs-header 里的链接，摘要是后面第一段正文；
    没有标题链接的卡片（搜索框、筛选、相关搜索）跳过。"""
    rows = []
    for chunk in html_text.split("data-druid-card-template-key=")[1:]:
        a = re.search(r'cs-header".*?<a href="([^"]+)"[^>]*>(.*?)</a>', chunk, re.S)
        if not a:
            continue
        snippet = re.search(r'<span class="text-underline-hover">(.*?)</span>', chunk[a.end():], re.S)
        rows.append({"url": _jump_target(html.unescape(a.group(1))),
                     "title": html.unescape(re.sub(r"<[^>]+>", "", a.group(2))),
                     "snippet": html.unescape(re.sub(r"<[^>]+>", "", snippet.group(1))) if snippet else ""})
    return _clean(rows)


def parse_wiki(text: str) -> list[SearchResult]:
    """维基百科搜索接口的 JSON：词条名 → 词条网址，摘要去掉高亮标签。"""
    try:
        found = json.loads(text)["query"]["search"]
    except (ValueError, KeyError, TypeError):
        return []
    return _clean([{"url": "https://zh.wikipedia.org/wiki/" + urllib.parse.quote(str(x.get("title", "")).replace(" ", "_")),
                    "title": str(x.get("title", "")), "snippet": html.unescape(re.sub(r"<[^>]+>", "", str(x.get("snippet", ""))))}
                   for x in found if isinstance(x, dict)])


# 同时问，结果合成一份；拦了我们的先歇着。最后一项是分量：维基百科只懂词条（人物、概念、历史），别的问题常搜出不相关的，给一半
ENGINES = ((DDG, parse_ddg, 1.0), (BRAVE, parse_brave, 1.0), (SO, parse_so, 1.0), (BING, parse_bing, 1.0),
           (TOUTIAO, parse_toutiao, 1.0), (WIKI, parse_wiki, 0.5))


def _answered(outs: list, engines) -> bool:
    """有没有哪家真的答了（给了结果，或者写明没有）。只有维基百科说没有不算数：它只懂词条。"""
    return any(x or e[0] != WIKI for x, e in zip(outs, engines, strict=True) if isinstance(x, list))


def _squeeze(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _clean(rows: list[dict]) -> list[SearchResult]:
    out, seen = [], set()
    for r in rows:
        url, title = r["url"].strip(), _squeeze(r["title"])
        if not url.startswith(("http://", "https://")) or not title or url in seen:
            continue
        seen.add(url)
        out.append(SearchResult(title[:120], url, _squeeze(r["snippet"])[:300], r.get("published")))
    return out


ROW, ROW_END, CELL = "\x01", "\x02", "\x03"  # 表格的行、格子从哪开始：先占个位，_rows 合成一行时去掉
_ROW = {"tr", "td", "th"}
ROW_MAX = 300  # 一行最多多少字，再长的是拿表格排版的


class _Text(HTMLParser):
    """网页正文：跳过 _SKIP 里的标签（脚本、导航……），块级标签换行；<article> / <main> 的文字另记一份。
    和浏览器一样，源码里的换行只算空格（<pre> 除外）；表格的一行合成一行（_rows）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.title = ""
        self.in_title = False
        self.parts: list[str] = []
        self.in_main: list[bool] = []  # 和 parts 一一对应：在不在 <article> / <main> 里
        self.boxes = Boxes()
        self.main = 0
        self.pre = 0

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        if tag in _SKIP and tag not in _VOID:
            self.skip += 1
        if tag in ("article", "main"):
            self.main += 1
        self.pre += tag == "pre"
        if tag in _BLOCK:
            self._add("\n")
        if tag in _ROW:
            self._add(ROW if tag == "tr" else CELL)
        if tag not in _VOID and not self.skip:
            self.boxes.opened(tag, attrs, len(self.parts))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if not self.skip:
            self.boxes.closed(tag, len(self.parts))
        if tag in _SKIP and self.skip:
            self.skip -= 1
        if tag in ("article", "main") and self.main:
            self.main -= 1
        if tag == "pre" and self.pre:
            self.pre -= 1
        if tag == "tr":
            self._add(ROW_END)
        if tag in _BLOCK:
            self._add("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
            return
        if not self.skip:
            self._add(data if self.pre else re.sub(r"\s*[\r\n]\s*", " ", data))

    def _add(self, text: str) -> None:
        self.parts.append(text)
        self.in_main.append(self.main > 0)


def _row(m: re.Match) -> str:
    """表格的一行：每格的字用 | 隔开，写在同一行上。排版用的大表格（一格里就是一大段）照原样分行。"""
    cells = [re.sub(r"\s+", " ", c).strip() for c in m[1].split(CELL)[1:]]
    line = " | ".join(cells)
    return f"\n{line}\n" if len(cells) > 1 and any(cells) and len(line) <= ROW_MAX else m[1].replace(CELL, "\n")


def _rows(text: str) -> str:
    """从最里层的表格往外合；没写 </tr> 的下一行开头就是上一行的结尾。"""
    text = re.sub(f"{ROW}([^{ROW}{ROW_END}]*)(?={ROW})", lambda m: _row(m) if CELL in m[1] else m[0], text)
    text = re.sub(f"{ROW}([^{ROW}{ROW_END}]*){ROW_END}", _row, text)
    return re.sub(f"[{ROW}{ROW_END}{CELL}]", "\n", text)


def _lines(parts: list[str]) -> str:
    lines = (re.sub(r"[ \t　\xa0]+", " ", x).strip() for x in _rows("".join(parts)).split("\n"))
    return "\n".join(x for x in lines if x)


def page_text(html: str) -> tuple[str, str]:
    """（标题, 正文）。"""
    p = _Text()
    p.feed(html)
    fold(p.parts, p.boxes.done(len(p.parts)))
    main, whole = _lines([x for x, inside in zip(p.parts, p.in_main, strict=True) if inside]), _lines(p.parts)
    return _squeeze(p.title), main if len(main) >= max(MIN_TEXT, len(whole) // 4) else whole


class HttpWebLookup:
    """render(url) → (最终地址, 标题, 正文, 网页原文；没写价格的网页原文是空的) 或 None：
    后台网页窗口读正文（工作室接上 automation/media/page_read.read）。
    lister(url) → dict 或 None：后台网页窗口抓列表（工作室接上 automation/media/page_list.read）。"""

    def __init__(self, get=get, render=None, lister=None, probe=None) -> None:
        """probe() → 现在上不上得了网；换了 get 又没给 probe 的当成一直通。"""
        self.online = probe or (online if get is _http_get else lambda: True)
        self._get = get
        self._render = render
        self._lister = lister
        self._lock = threading.Lock()
        self._running = 0  # 正在搜的有几个词
        self._turn = 0  # 词多时轮到从哪家问起
        self._decoys: dict[str, int] = {}  # 引擎 → 连着几次给了不相干的
        self._strikes: dict[str, int] = {}  # 引擎 → 连着被拦了几次，正常答过一次就清零
        self._blocked: dict[str, float] = {}  # 引擎 → 到什么时候之前先不用（monotonic）

    def search(self, query: str, count: int = 8, allowed: tuple[str, ...] = (),
               blocked: tuple[str, ...] = ()) -> list[SearchResult]:
        """几个搜索引擎同时搜，结果合成一份（同一网页只留一条，几家都排前面的排前面）；
        拦了我们的引擎先歇 BLOCK_COOLDOWN，其余照常。"""
        query = query.strip()
        if not query:
            raise WebUnavailable("没有要搜的内容")
        q = query + "".join(f" site:{d}" for d in allowed[:1])  # 只要某个网站：交给搜索引擎先筛，回来再按域名核对
        now = time.monotonic()
        live = [e for e in ENGINES if self._blocked.get(e[0], 0) <= now]
        if not live:
            back = max(1, round(min(self._blocked.values()) - now))
            raise WebUnavailable(f"搜索引擎暂时用不了（都在歇着，最快 {back} 秒后有一家能用）：" + (
                f"wait {back} 秒再搜" if back <= SHORT_WAIT else BY_HAND))
        if len(query.split()) > WIKI_WORDS:
            live = [e for e in live if e[0] != WIKI] or live
        later: list = []  # 这次没轮到的
        with self._lock:
            self._running += 1
            if self._running > WIDE and len(live) > FEW:
                start, self._turn = self._turn, self._turn + FEW
                order = [live[(start + i) % len(live)] for i in range(len(live))]
                live, later = order[:FEW], order[FEW:]
        try:
            outs = self._ask(live, q)
            if later and not _answered(outs, live):  # 轮到的几家都没给：补问剩下还能用的
                now = time.monotonic()
                if more := [e for e in later if self._blocked.get(e[0], 0) <= now]:
                    live, outs = [*live, *more], [*outs, *self._ask(more, q)]
        finally:
            with self._lock:
                self._running -= 1
        if all(isinstance(x, str) and x.startswith(_NO_LINK) for x in outs) and not self.online():
            raise NetworkDown(_OFFLINE)
        ok = [(x, e[2]) for x, e in zip(outs, live, strict=True) if isinstance(x, list)]
        if not _answered(outs, live):
            if DECOY in outs:
                raise WebUnavailable(f"{DECOY}：换几个更短、更常见的词再搜一次，还是这样就照实说没查到")
            why = next((x for x in outs if isinstance(x, str) and x), "")
            raise WebUnavailable(f"搜索引擎暂时用不了（{why or '都在歇着'}）：{BY_HAND}")
        merged = fuse([x for x, _ in ok], [w for _, w in ok])
        got = [r for r in merged if (not allowed or _on(r.url, allowed)) and not _on(r.url, blocked)]
        return got[:count]

    def _ask(self, engines, q: str) -> list[list[SearchResult] | str]:
        """同时问这几家，按给的先后交回。"""
        pool = ThreadPoolExecutor(len(engines))
        try:
            asked = [pool.submit(self._one, e[0], e[1], q) for e in engines]
            if not wait(asked, timeout=SLOW).done and not self.online():
                raise NetworkDown(_OFFLINE)
            return [x.result() for x in asked]
        finally:
            pool.shutdown(wait=False)

    def _rest(self, url: str) -> None:
        """这家拦了我们：先歇着，连着被拦就越歇越久。同时发出去的几个词一起被拦只算一次。"""
        with self._lock:
            now = time.monotonic()
            if self._blocked.get(url, 0) > now:
                return
            times = self._strikes[url] = self._strikes.get(url, 0) + 1
            self._blocked[url] = now + min(BLOCK_COOLDOWN * 2 ** (times - 1), BLOCK_MAX)

    def _unhelpful(self, url: str) -> None:
        """这家给了不相干的或者空页：连着几次就先歇着。只剩这一家时不歇：换个词它可能就答对了。"""
        with self._lock:
            times = self._decoys[url] = self._decoys.get(url, 0) + 1
            now = time.monotonic()
            others = any(e[0] not in (url, WIKI) and self._blocked.get(e[0], 0) <= now for e in ENGINES)
            if times >= DECOYS and others:
                self._decoys.pop(url, None)
                self._blocked[url] = now + BLOCK_COOLDOWN

    def episodes(self, titles: list[str]) -> list[SearchResult]:
        """剧集现在更新到第几集：看各家视频网站自己的搜索页。没有后台网页窗口就是空的。"""
        return episodes.look_up(titles, self._render) if self._render else []

    def _one(self, url: str, parse, q: str) -> list[SearchResult] | str:
        """问一个搜索引擎：结果列表，或者用不了的原因。"""
        try:
            _, ctype, body = self._get(url.format(q=urllib.parse.quote(q)))
        except WebUnavailable as e:
            if re.search(r"429|403", str(e)):  # 太频繁 / 不让程序搜：先歇着
                self._rest(url)
            return str(e)
        page = decode(body, ctype)
        found = parse(page)
        if not found and _CHALLENGE.search(page):  # 被当成机器人：这个引擎先歇一会儿
            self._rest(url)
            return "搜索引擎要人机验证"
        if not found and url != WIKI and not _NO_HITS.search(page):
            self._unhelpful(url)
            return EMPTY
        related = on_topic(q, found)
        if found and not related:
            self._unhelpful(url)
            return DECOY
        with self._lock:
            self._decoys.pop(url, None)
            if found:
                self._strikes.pop(url, None)
        return related

    def fetch(self, url: str, max_chars: int = 6000) -> WebPage:
        if not url.startswith(("http://", "https://")):
            raise WebUnavailable("只能打开 http / https 的网址")
        try:
            final, title, text, day, items = self._direct(url)
        except WebUnavailable as e:
            if str(e).startswith(_NO_LINK) and not self.online():
                raise NetworkDown(_OFFLINE) from e
            got = self._render(url) if self._render is not None and not str(e).startswith(_NOT_PAGE) else None
            if got is None or len(got[2].strip()) < MIN_TEXT:
                raise
            final, title, text, source = got
            text, day, items = _lines([text]), None, priced_links(source, final)
        if _GATE.search(title) or (len(text) < 600 and _GATE.search(text)):
            raise WebUnavailable("这个网站要先过人机验证，读不了，换一个来源")
        today = date.today()
        return WebPage(final, title, text[:max_chars], cut=len(text) > max_chars, items=items,
                       published=freshness.trusted(final, day or freshness.published(final, text, today), today))

    def peek(self, url: str, max_chars: int = 6000) -> WebPage:
        """只直接下载读一眼，读不出不换后台网页窗口：搜索时顺手打开前几页用。"""
        final, title, text, day, items = self._direct(url)
        if _GATE.search(title) or (len(text) < 600 and _GATE.search(text)):
            raise WebUnavailable("这个网站要先过人机验证，读不了，换一个来源")
        today = date.today()
        return WebPage(final, title, text[:max_chars], cut=len(text) > max_chars, items=items,
                       published=freshness.trusted(final, day or freshness.published(final, text, today), today))

    def list_page(self, url: str) -> WebList:
        if not url.startswith(("http://", "https://")):
            raise WebUnavailable("只能打开 http / https 的网址")
        if self._lister is None:
            raise WebUnavailable("这里还不能在后台打开网页")
        got = self._lister(url)
        if not got:
            if not self.online():
                raise NetworkDown(_OFFLINE)
            raise WebUnavailable("这个网页没打开，或者一直没加载完")
        title, head = str(got.get("title") or ""), str(got.get("head") or "")
        groups = tuple(tuple(ListItem(str(it.get("url") or ""), str(it.get("title") or ""), str(it.get("text") or ""),
                                      tuple((str(p[0]), str(p[1])) for p in it.get("parts") or []
                                            if isinstance(p, list) and len(p) == 2))
                             for it in g if isinstance(it, dict) and it.get("url"))
                       for g in got.get("groups") or [] if isinstance(g, list))
        groups = tuple(g for g in groups if g)
        if _GATE.search(title) or (_GATE.search(head) and not groups):
            raise WebUnavailable("这个网站要先过人机验证，抓不了")
        if got.get("refused"):
            raise WebUnavailable("这个网站这会儿不让在后台读列表，再抓也一样：改用 open 打开这个网址，再 read_all 读")
        if not groups:
            raise WebUnavailable("这个网页上没找到列表" + ("（多半要登录才显示）" if _LOGIN.search(head) else ""))
        return WebList(str(got.get("url") or url), title, groups, next=str(got.get("next") or ""),
                       page=int(got.get("page") or 1), last=int(got.get("last") or 0),
                       counts=tuple(str(x) for x in got.get("counts") or [])[:6], clicked=int(got.get("clicked") or 0),
                       more=bool(got.get("more")))

    def _direct(self, url: str) -> tuple[str, str, str, date | None, tuple[ListItem, ...]]:
        """直接下载读正文；最后两项是网页元数据里的发布日期、清单里每样东西的链接。"""
        final, ctype, body = self._get(url)
        kind = ctype.split(";")[0].strip().lower()
        day: date | None = None
        items: tuple[ListItem, ...] = ()
        if kind in ("text/plain", "text/markdown"):
            title, text = "", decode(body, ctype).strip()
        elif kind in ("", "text/html", "application/xhtml+xml"):
            html = decode(body, ctype)
            title, text = page_text(html)
            day, items = freshness.from_html(html, date.today()), priced_links(html, final)
        else:
            raise WebUnavailable(f"{_NOT_PAGE}（{kind}），读不了里面的字")
        if len(text) < MIN_TEXT:
            raise WebUnavailable("这个网页的正文要靠脚本才显示，直接读读不出来")
        return final, title, text, day, items
