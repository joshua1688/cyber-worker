"""来源是哪天发的（publication date / recency）：旧文章里的「现在」只是它写的那天的。

日期由程序从网页元数据、网址、正文开头和搜索摘要里认，认不出就不说；回答把旧来源的数写成现在的，由 touch_up 送去改。
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, timedelta

from cyber_worker.engine.ports.web import SearchResult

OLD_DAYS = 45      # 隔了这么多天，会变的数（价格、集数、排名）就不能当现在的
YEAR = 365
BOOST, OLD_DROP, STALE_DROP = 2, 1, 4  # 重排时最近的往前挪几位；旧的、一年以上的往后挪几位
HEAD = 500         # 发布日期写在正文开头这么多字里，再往后的多半是文章讲到的日子
_DATE = re.compile(r"(?<!\d)(20\d{2})\s*(?:年|[-/.])\s*(1[0-2]|0?[1-9])\s*(?:月|[-/.])\s*(3[01]|[12]\d|0?[1-9])(?!\d)")
_IN_URL = re.compile(r"/t?(20\d{2})[-/]?(1[0-2]|0[1-9])[-/]?(3[01]|[12]\d|0[1-9])(?=[/_.\-tA-Z]|$)")
BYLINE = 60        # 「作者 · 日期 · 来源」这样的一行最多多长
_EVENT = re.compile(r"上映|开播|首播|播出|出生|上市|成立|开业|举[办行]")
_AGO = re.compile(r"(?<!\d)(\d{1,2})\s*(分钟|小时|天|周|个月)前")
_META = re.compile(r"<meta\b[^>]*(?:published_time|pubdate|publishdate|datePublished|og:release_date)[^>]*>", re.I)
_JSON_LD = re.compile(r'"datePublished"\s*:\s*"([^"]{8,40})"')
_NOW = re.compile(r"现在|现任|目前|当前|如今|最新|今年|这个月|本月|更新[至到]")
_FIGURE = re.compile(r"[¥￥$]\s*\d|\d\s*(?:万|亿|%|％|元|块|美元|分|名|位|人|家|集|期|版|折)")  # 会变的多半是这几类数
# 网址像一篇文章：带编号、日期、.html。不像的多半是一直在更新的页面（官网首页、下载页），标的旧日期不作数
_ARTICLE = re.compile(r"\d{4,}|\.s?html?(?:$|\?)|/(?:articles?|news|posts?|blog|p|a)/", re.I)
_WHEN = re.compile(r"20\d{2}\s*年|\d{1,2}\s*月|截至|截止|当时|那时|去年|前年|前的")


def _made(y: str, m: str, d: str, today: date) -> date | None:
    try:
        day = date(int(y), int(m), int(d))
    except ValueError:
        return None
    return day if day <= today + timedelta(days=1) else None  # 将来的日子是活动、上映日，不是发布日


def _first(pattern: re.Pattern[str], text: str, today: date) -> date | None:
    return next((day for m in pattern.finditer(text) if (day := _made(m[1], m[2], m[3], today))), None)


def from_html(html: str, today: date) -> date | None:
    """网页自己声明的发布日期。"""
    said = " ".join([*(m[0] for m in _META.finditer(html)), *_JSON_LD.findall(html)])
    return _first(_DATE, said, today)


def published(url: str, text: str, today: date) -> date | None:
    """从网址、开头的字认发布日期；认不出是 None。"""
    if day := _first(_IN_URL, url, today):
        return day
    head = text[:HEAD]
    for line in head.splitlines():  # 单独一行的日期、开头就是日期的才是发布日；句子里的多半是文章讲到的事
        alone = len(line) <= BYLINE and not _EVENT.search(line)
        if (day := _first(_DATE, line if alone else line[:16], today)) and not _EVENT.search(line[:BYLINE]):
            return day
    if ago := _AGO.search(head):
        unit = {"分钟": 0, "小时": 0, "天": 1, "周": 7, "个月": 30}[ago[2]]
        return today - timedelta(days=int(ago[1]) * unit)
    return None


def dated(result: SearchResult, today: date) -> date | None:
    """一条搜索结果是哪天发的。"""
    return trusted(result.url, result.published or published(result.url, result.snippet, today), today)


def trusted(url: str, day: date | None, today: date) -> date | None:
    """认出来的日期作不作数：一直在更新的页面（官网首页、下载页）标着旧日期的，当不知道。"""
    path = re.sub(r"^https?://[^/]*", "", url)
    return None if day and is_old(day, today) and not _ARTICLE.search(path) else day


def is_old(day: date, today: date) -> bool:
    return (today - day).days >= OLD_DAYS


def newest_first(results: Iterable[SearchResult], today: date) -> list[SearchResult]:
    """重排（recency boost）：相关程度差不多时新的在前。只挪几位，很对题的旧文章不会被不对题的新文章压下去。"""
    def place(i: int, day: date | None) -> int:
        if day is None:
            return i
        return i - BOOST if not is_old(day, today) else i + (STALE_DROP if (today - day).days >= YEAR else OLD_DROP)
    ranked = [(place(i, dated(r, today)), i, r) for i, r in enumerate(results)]
    return [r for _, _, r in sorted(ranked, key=lambda x: x[:2])]


def told(day: date | None, today: date, volatile: bool = False) -> str:
    """写给模型看的一小段：「发布于 2026-09-08，约 3 个月前，里面的「现在」是那时的」。
    volatile：查的是会变的事，认不出日期也说一声。"""
    if day is None:
        return "日期不明" if volatile else ""
    days = (today - day).days
    if days < OLD_DAYS:
        return f"发布于 {day}"
    ago = f"约 {round(days / 30)} 个月前" if days < 700 else f"约 {round(days / 365)} 年前"
    return f"发布于 {day}，{ago}，里面的「现在」是那时的"


def passed_off_as_now(sentence: str, day: date | None, today: date, volatile: bool = False) -> bool:
    """这句话说的是「现在」，依据却是旧来源，又没说是什么时候的。
    volatile：来源是查会变的事时搜到的，没写「现在」两个字的数、不带数字的「现任」也算。"""
    if day is None or not is_old(day, today) or _WHEN.search(sentence):
        return False
    now = bool(_NOW.search(sentence))
    return now or bool(_FIGURE.search(sentence)) if volatile else now and bool(re.search(r"\d", sentence))
