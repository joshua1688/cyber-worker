"""用后台网页抓一个网页上的列表（list extraction）：页面上重复出现的卡片一组组交回，再加翻页信息。
只读公开网页：不带登录状态，不填；脚本 page_list.js 往下滚几屏让懒加载的内容出来，
翻页靠按钮的点按钮接着收（最多 10 页）。没有外壳（Windows 还没写）就是 None。
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

from cyber_worker.automation.media import headless

SCRIPT = Path(__file__).with_name("page_list.js")
WAIT = 75.0  # 最多等这么久（打开 + 字稳住 + 滚几屏 + 点翻页按钮；脚本自己 50 秒内停手交回）


def read(url: str, path: str | None = None, wait: float = WAIT) -> dict | None:
    """{url, title, head, groups: [[{url, title, text}]], counts, clicked, more, next, last, page}；
    读不到（没外壳、超时）是 None。"""
    with closing(headless.run(url, SCRIPT, wait, path)) as rows:
        for row in rows:
            if row is not None and "groups" in row:
                return row
    return None
