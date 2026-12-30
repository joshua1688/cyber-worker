"""带签名的接口（地址里有网站自己算的签名，改了参数网站不认）要后面几页：在后台网页（headless）里打开那个网页，
一直滚到底，让网页自己带着签名去要；请求经抓包代理记下来，调用方再从记录里取。只滚动，不点、不改页面。"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.media import headless

SCRIPT = Path(__file__).with_name("page_more.js")
PER_PAGE = 4.0     # 秒：每要一页大约等这么久
LEAST = 12.0
MOST = 90.0


def scroll_page(url: str, pages: int, enough: Callable[[], bool], stop: Callable[[], bool] = lambda: False,
                path: str | None = None) -> str:
    """打开网页一直往下滚，直到 enough()（拿够了）、页面滚不动了、到时间或 stop()。返回停下的原因；没有后台网页是空。"""
    if not headless.available(path):
        return ""
    seconds = min(MOST, max(LEAST, pages * PER_PAGE))
    end = time.monotonic() + seconds
    rows = headless.run(url, SCRIPT, seconds, path)
    try:
        for row in rows:
            if stop():
                return "停下了"
            if enough():
                return "够了"
            if isinstance(row, dict) and row.get("done"):
                return "网页滚到底了"
            if time.monotonic() > end:
                break
    finally:
        close = getattr(rows, "close", None)  # 停下就关掉后台网页
        if callable(close):
            close()
    return "到时间了"
