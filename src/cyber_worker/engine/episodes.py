"""剧集更新到第几集（episode status）：从视频网站自己的搜索页上截出片名和集数那一小段。

文章、问答里的集数常常是几个月前的；视频网站的搜索页写着现在的（「更新至第 114 话」）。
排版各家不同，这里只认「片名附近的集数」，不解析页面结构；是不是同一部由模型看截出来的原文判断。
"""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor

from cyber_worker.engine.ports.web import SearchResult

SITES = (("哔哩哔哩", "https://search.bilibili.com/bangumi?keyword={q}"),
         ("爱奇艺", "https://so.iqiyi.com/so/q_{q}"),
         ("优酷", "https://so.youku.com/search/q_{q}"),
         ("腾讯视频", "https://v.qq.com/x/search/?q={q}"),
         ("芒果TV", "https://so.mgtv.com/so?k={q}"))
TITLES_MAX = 5     # 一次最多查几部
AT_ONCE = 4        # 同时开几个后台网页：再多会把电脑拖慢
AROUND = 4         # 集数和片名隔这么多行以内算说的是它
SHOWN = 2          # 一个网站最多截几段
LINE_MAX = 90
# 片名后面还能跟什么（哪一季、哪一版）：跟别的多半是讲它的视频、周边，不是它
_EDITION = re.compile(r"(?:动画|tv|电视剧|剧场|动漫|国语|日语|年番|第?[\d一二三四五六七八九十]+季?|版)*")
_COUNT = re.compile(r"更新?至\s*(?:第\s*)?\d+\s*[集话期回]|全\s*\d+\s*[集话期回]|\d+\s*[集话期回]全|看至第?\s*\d+\s*[集话期回]|"
                    r"\d{4}-\d{2}-\d{2}\s*第\s*\d+\s*期")
_LEAD_IN = {"与", "和", "跟", "喜欢", "看过", "搜索"}
_SHELF = re.compile(r"^(?:动画|年番|第?[\d一二三四五六七八九十]+季?)*(?:相关|类似|同类|的人还|的人也|还喜欢)")
_PUNCT = re.compile(r"[\W_]+")


def _plain(text: str) -> str:
    return _PUNCT.sub("", text).lower()


def _in_heading(names: list[str], i: int) -> bool:
    """这个片名是不是「与《某某》相关」这类小标题里的：高亮把一句标题拆成几行，下面列的是别的作品。"""
    before, after = names[i - 1] if i else "", names[i + 1] if i + 1 < len(names) else ""
    return before in _LEAD_IN or bool(_SHELF.search(after))


def excerpts(title: str, page: str) -> tuple[list[str], bool]:
    """（片名和集数挨在一起的几段原文, 名字对得上没有）。名字对不上时给页面上第一处集数：可能是别名（海贼王 / 航海王）。"""
    lines = [x.strip()[:LINE_MAX] for x in page.splitlines() if x.strip(" \u200b\t")]
    want = _plain(title)
    marks = [i for i, x in enumerate(lines) if _COUNT.search(x)]
    names = [_plain(x) for x in lines]
    named = [i for i, n in enumerate(names) if want and n.startswith(want) and _EDITION.fullmatch(n[len(want):])
             and not _in_heading(names, i)]
    out: list[str] = []
    used = -1
    for i in marks:
        close = min(named, key=lambda n: abs(n - i), default=None)
        if close is None or abs(close - i) > AROUND or i <= used:
            continue
        a, b = max(used + 1, min(i, close) - 1, 0), min(len(lines), max(i, close) + 3)
        out.append(" / ".join(lines[a:b]))
        used = b
        if len(out) == SHOWN:
            break
    if out:
        return out, True
    first = lines[max(0, marks[0] - AROUND):marks[0] + AROUND] if marks else []
    return [" / ".join(first)] if first else [], False


def look_up(titles: Iterable[str], read: Callable[[str], tuple[str, str, str] | None]) -> list[SearchResult]:
    """几部片在各家视频网站上写着更新到哪：一家一条，没查到集数的不列；有一家名字对得上，对不上的就不要了。
    read(网址) → (最终地址, 标题, 正文)。"""
    jobs = [(t, site, url.format(q=urllib.parse.quote(t))) for t in list(titles)[:TITLES_MAX] for site, url in SITES]

    def one(job: tuple[str, str, str]) -> tuple[str, bool, SearchResult] | None:
        title, site, url = job
        try:
            got = read(url)
        except OSError:
            return None
        found, same = excerpts(title, got[2]) if got else ([], False)
        if not found:
            return None
        note = "" if same else "（页面上没有这个名字，可能是它的别名，也可能是别的作品，自己看）"
        return title, same, SearchResult(f"《{title}》{site}搜索页{note}", url, " ｜ ".join(found))
    with ThreadPoolExecutor(AT_ONCE) as pool:
        got = [r for r in pool.map(one, jobs) if r]
    sure = {title for title, same, _ in got if same}
    return [r for title, same, r in got if same or title not in sure]
