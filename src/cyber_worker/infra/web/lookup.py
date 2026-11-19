"""搜索和读网页，不开浏览器（不碰用户自己的浏览器）：直接请求搜索引擎的结果页、网页本身，从 HTML 里取出结果和正文。

- 搜索：DuckDuckGo 的 HTML 版（实测 1.5 秒 10 条，结果对题）。Bing 对不是浏览器的请求会给不相干的结果
  （实测问强化学习回「浙江省」），不相干的结果比没有更糟（模型会照着说），所以不用。
- 读网页：只读不动，跟着跳转；正文 = 去掉脚本、样式、导航、页眉页脚、表单以后的文字，有 <article> / <main> 优先用它。
- 直接读不到（网站拦程序：知乎 403、CSDN 521；正文要靠脚本显示）：交给 render（后台网页窗口，和 Safari 同一个内核）再读一次，
  只读不动。没有 render 就照实说读不出来。
"""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from cyber_worker.engine.ports.web import SearchResult, WebPage, WebUnavailable

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
      "Version/18.0 Safari/605.1.15")  # 常见浏览器的标识：不带任何用户信息
TIMEOUT = 10.0
MAX_BYTES = 3_000_000  # 网页最多读这么多字节
MIN_TEXT = 80  # 正文少于这么多字：多半是要靠脚本显示的网页
DDG = "https://html.duckduckgo.com/html/?q={q}"
_NOT_PAGE = "这不是网页"  # PDF、图片这类：换后台网页窗口也读不出字
# 人机验证、拦截页：不是网页内容，也不去过验证（只读公开内容）
_GATE = re.compile(r"安全验证|人机验证|验证码|滑块验证|访问异常|security verification|just a moment|attention required|"
                   r"captcha|verify you are human", re.I)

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
    """render(url) → (最终地址, 标题, 正文) 或 None：后台网页窗口读正文（工作室接上 flow/media/page_read.read）。"""

    def __init__(self, get=_get, render=None) -> None:
        self._get = get
        self._render = render

    def search(self, query: str, count: int = 8, allowed: tuple[str, ...] = (),
               blocked: tuple[str, ...] = ()) -> list[SearchResult]:
        query = query.strip()
        if not query:
            raise WebUnavailable("没有要搜的内容")
        q = query + "".join(f" site:{d}" for d in allowed[:1])  # 只要某个网站：交给搜索引擎先筛，回来再按域名核对
        try:
            _, ctype, body = self._get(DDG.format(q=urllib.parse.quote(q)))
        except WebUnavailable as e:
            raise WebUnavailable(f"搜索引擎连不上（{e}）") from e
        got = [r for r in parse_ddg(_decode(body, ctype)) if (not allowed or _on(r.url, allowed)) and not _on(r.url, blocked)]
        return got[:count]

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
