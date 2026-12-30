"""视频在原网站上的信息（作者、发布时间、播放量、点赞数、评论数）：只读网页公开写给搜索引擎看的标准元数据，
schema.org VideoObject（JSON-LD）、meta 标签、网页简介里的「播放量 123、点赞数 45」。网页没写的就没有，不猜。"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser

LD_TYPE = "application/ld+json"
TEXT_MAX = 100
_VIDEO_TYPES = {"videoobject", "movie", "episode", "tvepisode", "clip"}
_ACTIONS = {"watchaction": "plays", "viewaction": "plays", "likeaction": "likes", "commentaction": "comments"}
_NUMBER = r"\s*[:：]?\s*(\d[\d,]*(?:\.\d+)?)\s*([万亿]?)"
_WRITTEN = {"plays": re.compile(r"播放(?:量|数|次数)" + _NUMBER), "likes": re.compile(r"点赞(?:量|数)" + _NUMBER),
            "comments": re.compile(r"评论(?:量|数)" + _NUMBER)}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?")
_PUBLISHED = ("uploaddate", "datepublished", "article:published_time", "video:release_date", "og:video:release_date")


class _Head(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.metas: dict[str, str] = {}
        self.ld: list[str] = []
        self._in_ld = False

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "script":
            self._in_ld = a.get("type", "").strip().lower() == LD_TYPE
        elif tag == "meta" and a.get("content"):
            for key in ("property", "name", "itemprop"):
                if a.get(key):
                    self.metas.setdefault(a[key].lower(), a["content"])

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_ld = False

    def handle_data(self, data):
        if self._in_ld:
            self.ld.append(data)


def of_html(html: str) -> dict:
    head = _Head()
    head.feed(html)
    return read(head.metas, head.ld)


def of_row(row: dict) -> dict:
    """后台网页的脚本（page_title.js）报上来的一行。"""
    metas, ld = row.get("metas"), row.get("ld")
    return read({str(k).lower(): str(v) for k, v in metas.items()} if isinstance(metas, dict) else {},
                [str(x) for x in ld] if isinstance(ld, list) else [])


def read(metas: dict[str, str], ld: list[str]) -> dict:
    """{author, published, plays, likes, comments}，只有读到的那几项。"""
    video = next((v for text in ld for v in _videos(text)), {})
    about = " ".join(metas.get(k, "") for k in ("description", "og:description"))
    out: dict = {}
    site = metas.get("og:site_name", "").strip().lower()
    author = _name(video.get("author") or video.get("creator")) or _name(metas.get("author"))
    if author and author.lower() != site:
        out["author"] = author
    dates = [video.get("uploadDate"), video.get("datePublished"), *(metas.get(k) for k in _PUBLISHED)]
    if m := next((m for d in dates if isinstance(d, str) and (m := _DATE.match(d.strip()))), None):
        out["published"] = m.group().replace(" ", "T")
    said = _interactions(video)
    if "plays" not in said and (n := _count(video.get("interactionCount") or metas.get("interactioncount"))) is not None:
        said["plays"] = n
    for key, pattern in _WRITTEN.items():
        if key not in said and (m := pattern.search(about)):
            said[key] = round(float(m[1].replace(",", "")) * {"万": 1e4, "亿": 1e8}.get(m[2], 1))
    return out | said


def _videos(text: str) -> list[dict]:
    """一段 JSON-LD 里的视频对象（可能套在列表、@graph、网页对象里）。"""
    try:
        todo, found = [json.loads(text)], []
    except (ValueError, RecursionError):
        return []
    while todo:
        x = todo.pop(0)
        if isinstance(x, list):
            todo += x
        elif isinstance(x, dict):
            kind = x.get("@type")
            if any(str(k).lower() in _VIDEO_TYPES for k in (kind if isinstance(kind, list) else [kind])):
                found.append(x)
            todo += [x[k] for k in ("@graph", "mainEntity", "video") if k in x]
    return found


def _interactions(video: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    rows = video.get("interactionStatistic")
    for r in rows if isinstance(rows, list) else [rows]:
        if not isinstance(r, dict):
            continue
        kind = r.get("interactionType")
        kind = str(kind.get("@type") if isinstance(kind, dict) else kind or "").rsplit("/", 1)[-1].lower()
        n = _count(r.get("userInteractionCount"))
        if kind in _ACTIONS and n is not None:
            out.setdefault(_ACTIONS[kind], n)
    return out


def _count(value) -> int | None:
    text = str(value if value is not None else "").replace(",", "").strip()
    return int(text) if text.isascii() and text.isdigit() else None


def _name(value) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        value = value.get("name")
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return "" if "://" in text else text[:TEXT_MAX]
