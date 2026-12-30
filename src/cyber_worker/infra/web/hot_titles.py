"""现在热门的片名（每日小任务挑片用）：豆瓣公开的「热门」榜，不用登录，请求里不带任何用户信息。"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

URL = "https://movie.douban.com/j/search_subjects"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"
LISTS = {"tv": ("tv", "热门"), "anime": ("tv", "日本动画"), "movie": ("movie", "热门")}
COUNT = 30
UPDATING = "更新至"  # episodes_info 里这么写的是还在更新的


def _rows(kind: str, tag: str, timeout: float) -> list[dict]:
    query = urllib.parse.urlencode({"type": kind, "tag": tag, "page_limit": COUNT, "page_start": 0})
    req = urllib.request.Request(f"{URL}?{query}", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            got = json.loads(r.read().decode("utf-8")).get("subjects") or []
    except (OSError, ValueError, AttributeError):
        return []
    return [x for x in got if isinstance(x, dict) and x.get("title")]


def fetch(timeout: float = 3.0) -> dict[str, list[str]]:
    """{tv, anime, movie, updating: 正在更新的剧和动漫} → 片名，热的在前。三张榜一起取；一张也取不到就抛 OSError。"""
    with ThreadPoolExecutor(len(LISTS)) as pool:
        lists = dict(zip(LISTS, pool.map(lambda x: _rows(x[0], x[1], timeout), LISTS.values()), strict=True))
    if not any(lists.values()):
        raise OSError("热门榜取不到")
    out = {key: [str(x["title"]) for x in rows] for key, rows in lists.items()}
    out["updating"] = [str(x["title"]) for rows in lists.values() for x in rows if UPDATING in str(x.get("episodes_info") or "")]
    return out
