"""HTML 转成和 JSON 一样的对象树，让 records 用同一套办法认出一条条（数据写在网页 HTML 里、没有接口的网站）。

一个元素 → 一个对象：属性当字段（author、score、created-timestamp、datetime…，`data-` 前缀去掉）；
同一个父元素下同样标签 + 同样第一个 class 的元素有两个以上 → 一个列表（候选的「一条条」）。
按通用写法认出几样，放成 records 认得的字段名，并往上带到外层对象（直到碰上列表）：
作者链接（href 像个人主页）→ author_name；带时间的 title / datetime → created；
class / slot / id 里写着正文的元素 → content；写着赞、投票、分数的数字 → like_count。"""

from __future__ import annotations

import re
from datetime import datetime
from html.parser import HTMLParser

SKIP = {"script", "style", "svg", "noscript", "head", "meta", "link", "path", "iframe", "button", "input",
        "select", "option", "textarea", "form"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
PROFILE = re.compile(r"(^|/|\?)(user|users|u|people|member|members|space|profile|author|home)(/|\?id=|=)|/@[\w.-]+/?$|"
                     r"^/@|space\.bilibili\.com|/user/profile", re.I)
CONTENT = re.compile(r"(^|[-_\s])(comment|content|text|body|message|desc|commtext|reply|txt|md|rtjson|post-body)"
                     r"([-_\s]|$)", re.I)
LIKES = re.compile(r"(like|vote|score|digg|zan|upvote|praise|point)", re.I)
TIMEY = re.compile(r"(time|date|age|ago|ctime|publish|created)", re.I)
# 引用、转发的块：里面是别人的话（被回复的那条、原帖），认出的作者 / 正文 / 时间不往外带
QUOTED = re.compile(r"(quote|origin|forward|retweet|repost|reply[-_]?to|refer)", re.I)
DATE_TEXT = re.compile(r"\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?")
TIME_TEXT_MAX = 24
NUMBER = re.compile(r"^\s*([\d,.]+)\s*([万wWkK千])?\s*(points?|likes?|赞|分)?\s*$", re.I)
BUBBLE = ("author_name", "created", "content", "like_count", "depth")
NAME_MAX = 40
CONTENT_MIN = 2
NODES_MAX = 60000          # 再大的网页只看前面这么多个元素
DROP_ATTRS = {"class", "style", "slot", "tabindex", "role", "target", "rel", "loading", "decoding", "width", "height",
              "align", "valign", "border", "cellpadding", "cellspacing", "bgcolor", "color", "size", "face"}


class _El:
    __slots__ = ("attrs", "children", "parts", "tag")

    def __init__(self, tag: str, attrs: dict[str, str]):
        self.tag, self.attrs = tag, attrs
        self.children: list[_El] = []
        self.parts: list[str | _El] = []   # 自己的字和子元素按顺序（取全文用）


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _El("root", {})
        self.stack = [self.root]
        self.skipping = 0
        self.skip_tag = ""
        self.count = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if self.skipping:  # 只数同名的嵌套：里面没写结束标签的 <p>、<li> 不能让跳过永远停不下来
            if tag == self.skip_tag:
                self.skipping += 1
            return
        if tag in SKIP:
            if tag not in VOID:
                self.skipping, self.skip_tag = 1, tag
            return
        self.count += 1
        if self.count > NODES_MAX:
            return
        el = _El(tag, {k.lower(): (v or "") for k, v in attrs})
        self.stack[-1].children.append(el)
        self.stack[-1].parts.append(el)
        if tag not in VOID:
            self.stack.append(el)

    def handle_endtag(self, tag: str) -> None:
        if self.skipping:
            if tag == self.skip_tag:
                self.skipping -= 1
            return
        for i in range(len(self.stack) - 1, 0, -1):  # 没写结束标签的（<p>、<li>）跟着关掉
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        if not self.skipping and data.strip():
            self.stack[-1].parts.append(data)


def _text(el: _El) -> str:
    out: list[str] = []

    def walk(e: _El) -> None:
        for p in e.parts:
            if isinstance(p, str):
                out.append(p)
            else:
                if p.tag in ("p", "div", "br", "li"):
                    out.append(" ")
                walk(p)

    walk(el)
    return " ".join(" ".join(out).split())


def _time_of(v: str) -> str:
    v = v.strip()
    if not v or len(v) > 40:
        return ""
    try:
        at = datetime.fromisoformat(v.replace("Z", "+00:00").split(" ")[0] if "T" not in v else v.replace("Z", "+00:00"))
    except ValueError:
        return ""
    # 属性里写给程序看的「…T…」时间没写时区：按 UTC（机器时间的通常写法，HN 这样写）；给人看的「日期 时间」按本地
    return v + "Z" if "T" in v and at.tzinfo is None else v


def _key(el: _El) -> str:
    cls = (el.attrs.get("class") or "").split()
    return re.sub(r"\W", "_", el.tag + ("_" + cls[0] if cls else "")).lower()


def _entry_like(el: _El) -> bool:
    """像一条内容的元素（自定义元素 shreddit-comment、article、li，或 class 写着评论 / 回复 / 帖子）：
    套在同类里面就是下级。普通 div / span 套 div / span 是排版，不算。"""
    first = (el.attrs.get("class") or "").split()[:1]
    return "-" in el.tag or el.tag in ("article", "li", "section") or \
        bool(first and re.search(r"comment|reply|post|thread", first[0], re.I))


def _convert(el: _El, above: frozenset[str] = frozenset()) -> dict:
    """`above` = 外层各元素的 key：里面又出现同一种元素（评论里套着回复评论）就是下级，只有一个也当列表。"""
    d: dict = {}
    for k, v in el.attrs.items():
        if k in DROP_ATTRS or k.startswith(("aria-", "on", "xmlns")):
            continue
        name = re.sub(r"\W", "_", k.removeprefix("data-")).lower()
        if v:
            d[name] = v
    marks = " ".join((el.attrs.get(a) or "") for a in ("class", "slot", "id", "itemprop"))
    href = el.attrs.get("href") or ""
    if el.tag == "a" and href and PROFILE.search(href):
        name = _text(el)
        if 0 < len(name) <= NAME_MAX:
            d["author_name"] = name
    for attr in ("datetime", "title", "data-time", "timestamp"):
        if (at := _time_of(el.attrs.get(attr) or "")) and (el.tag == "time" or TIMEY.search(marks) or attr != "title"):
            d["created"] = at
            break
    if "created" not in d and TIMEY.search(marks) and len(t := _text(el)) <= TIME_TEXT_MAX and any(c.isdigit() for c in t):
        m = DATE_TEXT.search(t)  # 时间只写在字里（「2026-12-12 19:46:49 浙江」「3 分钟前」）
        d["created"] = m.group(0) if m else t
    own = _text(el) if CONTENT.search(marks) else ""
    if (depth := el.attrs.get("depth") or el.attrs.get("indent") or "").isdigit():
        d["depth"] = int(depth)  # 平铺的树（HN 每条一行、靠缩进表示上下级）
    if LIKES.search(marks) and (m := NUMBER.match(_text(el))):
        d["like_count"] = int(float(m.group(1).replace(",", "")) * (10000 if (m.group(2) or "") in "万wW" and m.group(2)
                                                                    else 1000 if m.group(2) else 1))
    groups: dict[str, list[_El]] = {}
    for c in el.children:
        groups.setdefault(_key(c), []).append(c)
    inner = above | {_key(el)}
    for key, members in groups.items():
        kids = [_convert(c, inner) for c in members]
        if len(kids) >= 2 or (key in inner and _entry_like(members[0])):
            d[key + "_list"] = kids
            if any("author_name" in k or "created" in k for k in kids):
                own = ""  # 装着一条条（下级回复）的容器：它的字是下级的，不是自己的正文
            continue
        kid = kids[0]
        quoted = members[0].tag == "blockquote" or QUOTED.search(" ".join(
            (members[0].attrs.get(a) or "") for a in ("class", "slot", "id")))
        for b in () if quoted else BUBBLE:  # 单个子元素里认出的往外带（碰到列表就停：列表里的是各条自己的）
            if b in kid and b not in d:
                d[b] = kid[b]
            elif b == "content" and b in kid and kid[b] not in d[b] and len(kid[b]) > len(d[b]):
                d[b] = kid[b]  # 几块里都认出「正文」（署名行、正文块）：长的那块才是正文
        if kid:
            d[key] = kid
    deeper = d.get("content", "")
    if len(own) >= CONTENT_MIN and not (deeper in own and len(deeper) >= CONTENT_MIN):
        d["content"] = own  # 自己写着是正文：用自己的，除非里层专门放正文的那块是它的一部分（更准）
    return d


def tree(page: str) -> dict:
    p = _Parser()
    try:
        p.feed(page)
        p.close()
    except (AssertionError, ValueError):  # 写坏的 HTML：认到哪算哪
        pass
    return _convert(p.root)


def looks_html(body: bytes) -> bool:
    head = body[:400].lstrip().lower()
    return head.startswith((b"<!doctype html", b"<html", b"<div", b"<section", b"<article", b"<ul", b"<li", b"<table",
                            b"<tr", b"<p", b"<span", b"<shreddit", b"<faceplate", b"<a ", b"<!--", b"<main", b"<body"))
