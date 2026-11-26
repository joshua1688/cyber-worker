"""搜索和读网页，不开浏览器（不碰用户自己的浏览器）：直接请求搜索引擎的结果页、网页本身，从 HTML 里取出结果和正文。

- 搜索：DuckDuckGo 的 HTML 版（实测 1.5 秒 10 条，结果对题）。Bing 对不是浏览器的请求会给不相干的结果
  （实测问强化学习回「浙江省」），不相干的结果比没有更糟（模型会照着说），所以不用。
- 读网页：只读不动，跟着跳转；正文 = 去掉脚本、样式、导航、页眉页脚、表单以后的文字，有 <article> / <main> 优先用它。
- 直接读不到（网站拦程序：知乎 403、CSDN 521；正文要靠脚本显示）：交给 render（后台网页窗口，和 Safari 同一个内核）再读一次，
  只读不动。没有 render 就照实说读不出来。
- 抓列表：只用后台网页（列表多半靠脚本加载），交给 lister；网站拦了、要登录才显示，照实说。
"""
from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

from cyber_worker.engine.ports.web import ListItem, SearchResult, WebList, WebPage, WebUnavailable, fuse

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
      "Version/18.0 Safari/605.1.15")  # 常见浏览器的标识：不带任何用户信息
TIMEOUT = 10.0
MAX_BYTES = 3_000_000  # 网页最多读这么多字节
MIN_TEXT = 80  # 正文少于这么多字：多半是要靠脚本显示的网页
DDG = "https://html.duckduckgo.com/html/?q={q}"
BRAVE = "https://search.brave.com/search?q={q}"
SO = "https://www.so.com/s?q={q}"
BING = "https://cn.bing.com/search?q={q}&ensearch=0"  # 必应国内版：国内连得稳，中文结果好
WIKI = "https://zh.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=5&srsearch={q}"  # 维基百科的免费接口
BLOCK_COOLDOWN = 600.0  # 搜索引擎拿人机验证拦了我们：这么久之内先用下一个
# 搜索引擎的人机验证页（搜得太勤被当成机器人）：不是「没有结果」，换下一个引擎；验证本身不去过
_CHALLENGE = re.compile(r"bots use DuckDuckGo|complete the following challenge|anomaly-modal|captcha", re.I)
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


def _get(url: str) -> tuple[str, str, bytes]:
    """（最终地址, Content-Type, 内容）。出错说人话。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6"})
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
        raise WebUnavailable(f"连不上：{getattr(e, 'reason', e)}") from e


def _decode(body: bytes, ctype: str) -> str:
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
                     "snippet": re.sub(r"^\d{4}年\d{1,2}月\d{1,2}日\s*·\s*", "", text)})  # 开头的日期另算，不进摘要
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
           (WIKI, parse_wiki, 0.5))


def _squeeze(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _clean(rows: list[dict]) -> list[SearchResult]:
    out, seen = [], set()
    for r in rows:
        url, title = r["url"].strip(), _squeeze(r["title"])
        if not url.startswith(("http://", "https://")) or not title or url in seen:
            continue
        seen.add(url)
        out.append(SearchResult(title[:120], url, _squeeze(r["snippet"])[:300]))
    return out


class _Text(HTMLParser):
    """网页正文：跳过 _SKIP 里的标签（脚本、导航……），块级标签换行；<article> / <main> 的文字另记一份。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.title = ""
        self.in_title = False
        self.parts: list[str] = []
        self.main_parts: list[str] = []
        self.main = 0

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        if tag in _SKIP and tag not in _VOID:
            self.skip += 1
        if tag in ("article", "main"):
            self.main += 1
        if tag in _BLOCK:
            self._add("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in _SKIP and self.skip:
            self.skip -= 1
        if tag in ("article", "main") and self.main:
            self.main -= 1
        if tag in _BLOCK:
            self._add("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
            return
        if not self.skip:
            self._add(data)

    def _add(self, text: str) -> None:
        self.parts.append(text)
        if self.main:
            self.main_parts.append(text)


def _lines(parts: list[str]) -> str:
    lines = (re.sub(r"[ \t　\xa0]+", " ", x).strip() for x in "".join(parts).splitlines())
    return "\n".join(x for x in lines if x)


def page_text(html: str) -> tuple[str, str]:
    """（标题, 正文）。"""
    p = _Text()
    p.feed(html)
    main, whole = _lines(p.main_parts), _lines(p.parts)
    return _squeeze(p.title), main if len(main) >= max(MIN_TEXT, len(whole) // 4) else whole


class HttpWebLookup:
    """render(url) → (最终地址, 标题, 正文) 或 None：后台网页窗口读正文（工作室接上 flow/media/page_read.read）。
    lister(url) → dict 或 None：后台网页窗口抓列表（工作室接上 flow/media/page_list.read）。"""

    def __init__(self, get=_get, render=None, lister=None) -> None:
        self._get = get
        self._render = render
        self._lister = lister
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
            raise WebUnavailable("搜索引擎暂时用不了（都在歇着），过几分钟再试")
        with ThreadPoolExecutor(len(live)) as pool:
            outs = list(pool.map(lambda e: self._one(e[0], e[1], q), live))
        ok = [(x, e[2]) for x, e in zip(outs, live, strict=True) if isinstance(x, list)]
        if not ok:
            why = next((x for x in outs if x), "")
            raise WebUnavailable(f"搜索引擎暂时用不了（{why or '都在歇着'}），过几分钟再试")
        merged = fuse([x for x, _ in ok], [w for _, w in ok])
        got = [r for r in merged if (not allowed or _on(r.url, allowed)) and not _on(r.url, blocked)]
        return got[:count]

    def _one(self, url: str, parse, q: str) -> list[SearchResult] | str:
        """问一个搜索引擎：结果列表，或者用不了的原因。"""
        try:
            _, ctype, body = self._get(url.format(q=urllib.parse.quote(q)))
        except WebUnavailable as e:
            if re.search(r"429|403", str(e)):  # 太频繁 / 不让程序搜：先歇着
                self._blocked[url] = time.monotonic() + BLOCK_COOLDOWN
            return str(e)
        page = _decode(body, ctype)
        found = parse(page)
        if not found and _CHALLENGE.search(page):  # 被当成机器人：这个引擎先歇一会儿
            self._blocked[url] = time.monotonic() + BLOCK_COOLDOWN
            return "搜索引擎要人机验证"
        return found

    def fetch(self, url: str, max_chars: int = 6000) -> WebPage:
        if not url.startswith(("http://", "https://")):
            raise WebUnavailable("只能打开 http / https 的网址")
        try:
            final, title, text = self._direct(url)
        except WebUnavailable as e:
            got = self._render(url) if self._render is not None and not str(e).startswith(_NOT_PAGE) else None
            if got is None or len(got[2].strip()) < MIN_TEXT:
                raise
            final, title, text = got
            text = _lines([text])
        if _GATE.search(title) or (len(text) < 600 and _GATE.search(text)):
            raise WebUnavailable("这个网站要先过人机验证，读不了，换一个来源")
        return WebPage(final, title, text[:max_chars], cut=len(text) > max_chars)

    def list_page(self, url: str) -> WebList:
        if not url.startswith(("http://", "https://")):
            raise WebUnavailable("只能打开 http / https 的网址")
        if self._lister is None:
            raise WebUnavailable("这里还不能在后台打开网页")
        got = self._lister(url)
        if not got:
            raise WebUnavailable("这个网页没打开，或者一直没加载完")
        title, head = str(got.get("title") or ""), str(got.get("head") or "")
        groups = tuple(tuple(ListItem(str(it.get("url") or ""), str(it.get("title") or ""), str(it.get("text") or ""))
                             for it in g if isinstance(it, dict) and it.get("url"))
                       for g in got.get("groups") or [] if isinstance(g, list))
        groups = tuple(g for g in groups if g)
        if _GATE.search(title) or (_GATE.search(head) and not groups):
            raise WebUnavailable("这个网站要先过人机验证，抓不了")
        if not groups:
            raise WebUnavailable("这个网页上没找到列表" + ("（多半要登录才显示）" if _LOGIN.search(head) else ""))
        return WebList(str(got.get("url") or url), title, groups, next=str(got.get("next") or ""),
                       page=int(got.get("page") or 1), last=int(got.get("last") or 0),
                       counts=tuple(str(x) for x in got.get("counts") or [])[:6], clicked=int(got.get("clicked") or 0),
                       more=bool(got.get("more")))

    def _direct(self, url: str) -> tuple[str, str, str]:
        """直接下载读正文。"""
        final, ctype, body = self._get(url)
        kind = ctype.split(";")[0].strip().lower()
        if kind in ("text/plain", "text/markdown"):
            title, text = "", _decode(body, ctype).strip()
        elif kind in ("", "text/html", "application/xhtml+xml"):
            title, text = page_text(_decode(body, ctype))
        else:
            raise WebUnavailable(f"{_NOT_PAGE}（{kind}），读不了里面的字")
        if len(text) < MIN_TEXT:
            raise WebUnavailable("这个网页的正文要靠脚本才显示，直接读读不出来")
        return final, title, text
