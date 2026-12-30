"""Adblock Plus / uBlock Origin 过滤规则（EasyList 这类）的网络规则部分：解析、建索引、判断一个请求拦不拦。

只认拦请求的规则（页面元素隐藏 `##` 那类要在网页里执行，不做）：
- `||example.com^`、`||example.com/ads/`、`/banner/*/img^`、`|https://x.com/a|` 这些地址模式；
- `@@` 开头的例外（放行，优先于拦）；
- 选项 `$script,image,xmlhttprequest,…`（类型，`~` 是不含）、`third-party` / `~third-party`（`3p` / `1p`）、
  `domain=a.com|~b.com`（发起的网页在哪）、`important`、`match-case`、`all`；别的选项（redirect、csp、removeparam…）
  改的不是拦不拦，整条不用。正则写法（`/…/`）不用。
索引：只写主机的规则放进主机表（按后缀查）；别的按里面最长的一个字词（不挨着 *）分桶，请求按地址里的字词查桶。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

TYPES = {"script", "image", "stylesheet", "xmlhttprequest", "subdocument", "media", "font", "ping", "other",
         "object", "websocket", "document"}
ALIASES = {"xhr": "xmlhttprequest", "css": "stylesheet", "frame": "subdocument", "3p": "third-party",
           "1p": "~third-party", "first-party": "~third-party", "~1p": "third-party", "~3p": "~third-party",
           "doc": "document", "from": "domain"}
HARMLESS = {"important", "match-case", "all"}

# Sec-Fetch-Dest → 规则里的类型
DEST = {"script": "script", "image": "image", "style": "stylesheet", "font": "font", "video": "media",
        "audio": "media", "track": "media", "iframe": "subdocument", "frame": "subdocument", "document": "document",
        "empty": "xmlhttprequest", "object": "object", "embed": "object", "worker": "script",
        "sharedworker": "script", "serviceworker": "script", "manifest": "other", "report": "ping"}

_TOKEN = re.compile(r"[a-z0-9%]{3,}")


@dataclass
class Rule:
    regex: str = ""                      # 空 = 只看主机（主机表里的）
    types: frozenset[str] = frozenset()  # 空 = 除了 document 都算
    not_types: frozenset[str] = frozenset()
    third: bool | None = None            # True 只拦跨站的，False 只拦本站的
    on: tuple[str, ...] = ()             # 只在这些网站的网页上
    off: tuple[str, ...] = ()            # 这些网站的网页上不算
    case: bool = False
    _compiled: re.Pattern | None = field(default=None, repr=False)

    def hits(self, url: str, kind: str, third: bool, page: str) -> bool:
        if self.types and kind not in self.types:
            return False
        if not self.types and kind == "document":
            return False
        if kind in self.not_types:
            return False
        if self.third is not None and self.third != third:
            return False
        if self.on and not any(_under(page, d) for d in self.on):
            return False
        if self.off and any(_under(page, d) for d in self.off):
            return False
        if not self.regex:
            return True
        if self._compiled is None:
            self._compiled = re.compile(self.regex, 0 if self.case else re.I)
        return self._compiled.search(url) is not None


def _under(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _regex(pattern: str) -> str:
    """地址模式 → 正则。"""
    head = ""
    if pattern.startswith("||"):
        head, pattern = r"^[a-z][a-z0-9+.-]*://(?:[^/?#]*\.)?", pattern[2:]
    elif pattern.startswith("|"):
        head, pattern = "^", pattern[1:]
    tail = ""
    if pattern.endswith("|"):
        tail, pattern = "$", pattern[:-1]
    body = "".join(".*" if c == "*" else r"(?:[^\w.%-]|$)" if c == "^" else re.escape(c) for c in pattern)
    return head + body + tail


def _token(pattern: str) -> str:
    """模式里最长、两头不挨着 * 的字词（查桶用）；没有就空（每次都要试的那桶，越少越好）。"""
    best = ""
    for m in _TOKEN.finditer(pattern.lower()):
        before = pattern[m.start() - 1] if m.start() else ""
        after = pattern[m.end()] if m.end() < len(pattern) else ""
        if "*" in (before, after):
            continue
        if len(m.group()) > len(best):
            best = m.group()
    return best


def parse(line: str) -> tuple[bool, str, Rule] | None:
    """一行规则 → (是不是例外, 只看主机时的主机名（否则空）, 规则)。不是网络规则、用不了的选项：None。"""
    line = line.strip()
    if not line or line[0] in "![" or "##" in line or "#@#" in line or "#?#" in line or "#$#" in line \
            or "#%#" in line or "$$" in line:
        return None
    allow = line.startswith("@@")
    if allow:
        line = line[2:]
    if line.startswith("/") and line.endswith("/") and len(line) > 2:
        return None  # 正则写法
    pattern, opts = line, ""
    cut = line.rfind("$")
    if cut > 0 and not line.startswith("/"):
        pattern, opts = line[:cut], line[cut + 1:]
    rule = Rule()
    types: set[str] = set()
    not_types: set[str] = set()
    for raw in filter(None, (o.strip() for o in opts.split(","))):
        o = ALIASES.get(raw.lower(), raw)
        low = o.lower()
        neg = low.startswith("~")
        name = ALIASES.get(low.lstrip("~"), low.lstrip("~"))
        if name in TYPES:
            (not_types if neg else types).add(name)
        elif low in ("third-party", "~third-party"):
            rule.third = not neg
        elif low.startswith(("domain=", "from=")):
            ds = o.split("=", 1)[1].lower().split("|")
            rule.on = tuple(d for d in ds if d and not d.startswith("~"))
            rule.off = tuple(d[1:] for d in ds if d.startswith("~"))
        elif low == "match-case":
            rule.case = True
        elif low in HARMLESS:
            continue
        else:
            return None  # redirect、csp、removeparam、popup… 不是单纯的拦不拦
    if types == {"document"}:
        return None  # 拦整个网页：我们从不拦网页本身
    rule.types, rule.not_types = frozenset(types - {"document"}), frozenset(not_types)
    if not pattern or pattern in ("*", "|", "||"):
        if not (rule.on or rule.types):
            return None  # 什么都拦的规则
        pattern = "*"
    host = ""
    m = re.fullmatch(r"\|\|([a-z0-9.-]+)\^?\|?", pattern.lower())
    if m and "." in m.group(1):
        host = m.group(1).strip(".")
    else:
        rule.regex = _regex(pattern)
    return allow, host, rule


class FilterSet:
    """一组过滤规则（可以加好几份列表）。"""

    def __init__(self) -> None:
        self._hosts: list[dict[str, list[Rule]]] = [{}, {}]    # [拦, 放行]：主机 → 规则
        self._buckets: list[dict[str, list[Rule]]] = [{}, {}]  # [拦, 放行]：字词 → 规则
        self.size = 0

    def add(self, text: str) -> int:
        n = 0
        for line in text.splitlines():
            got = parse(line)
            if got is None:
                continue
            allow, host, rule = got
            if host:
                self._hosts[allow].setdefault(host, []).append(rule)
            else:
                self._buckets[allow].setdefault(_token(_strip(line)), []).append(rule)
            n += 1
        self.size += n
        return n

    def _hit(self, allow: int, url: str, host: str, kind: str, third: bool, page: str) -> bool:
        parts = host.split(".")
        for i in range(len(parts) - 1):
            for rule in self._hosts[allow].get(".".join(parts[i:]), ()):
                if rule.hits(url, kind, third, page):
                    return True
        low = url.lower()
        for token in {"", *_TOKEN.findall(low)}:
            for rule in self._buckets[allow].get(token, ()):
                if rule.hits(url, kind, third, page):
                    return True
        return False

    def blocks(self, url: str, host: str, kind: str, third: bool, page: str) -> bool:
        """这个请求拦不拦：有拦的规则对上、又没有例外对上。page：发起它的网页的主机名。"""
        return self._hit(0, url, host, kind, third, page) and not self._hit(1, url, host, kind, third, page)


def _strip(line: str) -> str:
    line = line.strip()
    line = line[2:] if line.startswith("@@") else line
    cut = line.rfind("$")
    return line[:cut] if cut > 0 else line
