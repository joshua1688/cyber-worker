"""公开网页的标题：网站不让程序直接读网页时（反爬拒绝），在后台网页（headless）里跑 page_title.js，标题一出现就拿走。
这个平台没有后台网页就拿不到（空）。
同一个网页里还顺带读出视频在原网站上的信息（page_origin.py）。
另有 clean：去掉标题末尾的网站名、#话题标签，认出验证页 / 登录页的标题。"""
from __future__ import annotations

import re
import threading
import time
import urllib.parse
from contextlib import closing
from pathlib import Path

from cyber_worker.automation.media import headless, page_origin

SCRIPT = Path(__file__).with_name("page_title.js")
WAIT = 8.0    # 最多等几秒
GRACE = 1.5   # 拿到能用的标题后再等一会儿：单页应用可能还会换一次标题
SITE_PART = 12  # 末尾这么短的一段、紧挨着网站名的，也算网站名（「_哔哩哔哩_bilibili」）

_SEP = re.compile(r"\s*(?:_|\||｜| - | – | — |-)\s*")
_TAGS = re.compile(r"(?:\s*#[^\s#]+)+\s*$")
# 验证页、登录页、出错页：标题不是视频名
_NOT_TITLE = re.compile(r"安全验证|人机验证|验证码|滑块|访问异常|请稍候|just a moment|attention required|"
                        r"captcha|^\s*(?:登录|登陆|log ?in|sign ?in)\b|^\s*(?:403|404|500)\b|forbidden|not found", re.I)


def _brand(url: str) -> str:
    """链接的网站名（域名主体）：www.bilibili.com → bilibili。"""
    host = (urllib.parse.urlparse(url).hostname or "").lower().split(".")
    host = [h for h in host if h not in ("www", "m", "mobile")]
    return host[-2] if len(host) >= 2 else (host[0] if host else "")


def clean(title: str, url: str = "", site: str = "") -> str:
    """去掉末尾的网站名和 #话题标签；验证页、登录页这类不是视频名的返回空。"""
    title = re.sub(r"\s+", " ", title or "").strip()
    if not title or _NOT_TITLE.search(title):
        return ""
    brand, site = _brand(url), (site or "").strip().lower()
    parts, seps = _SEP.split(title), list(_SEP.finditer(title))
    cut = len(parts)
    for i in range(len(parts) - 1, 0, -1):  # 从末尾往前剥：先遇到网站名，紧挨着它的短段也一起剥
        p = parts[i].strip().lower()
        sitey = bool(p) and ((brand and brand in p) or (site and (p == site or site in p)))
        bare = seps[i - 1].group().strip() == "-" and seps[i - 1].group() == "-"  # 不带空格的 - 多半是标题里的字
        if sitey or (cut < len(parts) and len(p) <= SITE_PART and not bare):
            cut = i
        else:
            break
    if cut < len(parts):
        title = title[:seps[cut - 1].start()].strip()  # 第 cut 段前面那个分隔符之前
    if site and title.lower() == site:
        return ""
    title = _TAGS.sub("", title).strip()
    return "" if brand and title.lower() == brand else title


def read(url: str, path: str | None = None, wait: float = WAIT, grace: float = GRACE) -> str:
    """在后台网页里读标题（已去掉网站名）；拿不到返回空。path：外壳路径，默认看环境变量。"""
    return look(url, path, wait, grace)[0]


def look(url: str, path: str | None = None, wait: float = WAIT, grace: float = GRACE) -> tuple[str, dict]:
    """（标题，视频在原网站上的信息）。"""
    origin: dict = {}
    end, best = time.monotonic() + wait, ""
    with closing(headless.run(url, SCRIPT, wait, path)) as rows:
        for row in rows:
            if time.monotonic() >= end:
                break
            if row is None:
                continue
            og = clean(row.get("og") or "", url, row.get("site", ""))
            if og:  # 网页自己写好的视频标题（og:title），不会再换：直接用
                return og, page_origin.of_row(row)
            got = clean(row.get("title") or "", url, row.get("site", ""))
            if got:
                if not best:
                    end = min(end, time.monotonic() + grace)
                best, origin = got, page_origin.of_row(row) or origin
    return best, origin


class Lookup:
    """后台读标题，和下载同时跑；result() 等到读完（最多 wait 秒）。"""

    def __init__(self, url: str, path: str | None = None):
        self.title = ""
        self.origin: dict = {}
        self._t = threading.Thread(target=self._run, args=(url, path), daemon=True)
        self._t.start()

    def _run(self, url: str, path: str | None) -> None:
        self.title, self.origin = look(url, path)

    def result(self, timeout: float = WAIT) -> str:
        self._t.join(timeout)
        return self.title
