"""商品清单页里每样东西自己的链接（product listing extraction）：名字、价格、链接对上号。

正文只留字，几样东西看着就共用这一页的网址；这里把带价格、又有自己链接的条目单独认出来。
"""
from __future__ import annotations

import re
import urllib.parse
from collections import Counter
from html.parser import HTMLParser

from cyber_worker.engine.ports.web import ListItem

PRICE = re.compile(r"(?:[¥￥]|RMB|CNY)\s*\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s*元(?![\u4e00-\u9fff])", re.I)
MIN_ITEMS = 3   # 少于这么多样：不是清单
BACK = 4        # 价格前面最多往回看几行找名字
NAME_MIN = 4    # 名字至少这么长：「NEW」「黑色」「收藏」不是名字
NAME_MAX = 80
_SKIP = {"script", "style", "noscript", "template", "svg", "nav", "footer", "head"}
_INLINE = {"a", "span", "b", "i", "em", "strong", "small", "sup", "sub", "font", "u", "s", "del", "ins", "bdi", "img", "label"}


def _shape(url: str) -> str:
    """网址最后一段的样子（数字都换成 #）：同一种东西的网址长得一样，筛选、点评的不一样。"""
    return re.sub(r"\d+", "#", urllib.parse.urlsplit(url).path.rstrip("/").rpartition("/")[2])[-8:]


def _main_kind(items: list[ListItem]) -> list[ListItem]:
    """多半的网址是同一种样子：只留这一种；没有哪种过半就都留。"""
    shape, n = Counter(_shape(x.url) for x in items).most_common(1)[0]
    return [x for x in items if _shape(x.url) == shape] if n * 2 >= len(items) else items


class _Linked(HTMLParser):
    """一行行的字，每行记着它在哪个链接里（没有是空的）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[tuple[str, str]] = []
        self._line, self._line_url, self._url, self._skip = "", "", "", 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self._skip += 1
        elif tag == "a":
            self._url = dict(attrs).get("href") or ""
        if tag not in _INLINE:
            self._end_line()

    def handle_endtag(self, tag):
        if tag in _SKIP and self._skip:
            self._skip -= 1
        if tag not in _INLINE:
            self._end_line()
        if tag == "a":
            self._url = ""

    def handle_data(self, data):
        if self._skip or not data.strip():
            return
        self._line += data
        self._line_url = self._line_url or self._url

    def _end_line(self) -> None:
        if text := re.sub(r"\s+", " ", self._line).strip():
            self.rows.append((text, self._line_url))
        self._line = self._line_url = ""

    def close(self) -> None:
        super().close()
        self._end_line()


def _name(text: str) -> str:
    return PRICE.sub("", text).strip(" ·|-—:：")[:NAME_MAX]


def priced_links(page: str, base: str) -> tuple[ListItem, ...]:
    """网页上带价格、有自己链接的东西：（链接, 名字, 价格）。不是清单页是空的。"""
    if not PRICE.search(page.replace("&yen;", "¥").replace("&#165;", "¥")):
        return ()
    p = _Linked()
    p.feed(page)
    p.close()
    here = urllib.parse.urldefrag(base)[0]
    out: dict[str, ListItem] = {}
    used = -1  # 上一样的名字在第几行：不能拿来当下一样的
    for i, (text, own) in enumerate(p.rows):
        if not (price := PRICE.search(text)):
            continue
        for j in range(i, max(used, i - BACK - 1), -1):
            name, url = _name(p.rows[j][0]), p.rows[j][1] or (own if j < i else "")
            if len(name) < NAME_MIN or not url:
                continue
            full = urllib.parse.urldefrag(urllib.parse.urljoin(base, url))[0]
            if full.startswith(("http://", "https://")) and full != here:
                out.setdefault(full, ListItem(full, name, price[0].strip()))
                used = j
            break
    kept = _main_kind(list(out.values())) if out else []
    return tuple(kept) if len(kept) >= MIN_ITEMS else ()
