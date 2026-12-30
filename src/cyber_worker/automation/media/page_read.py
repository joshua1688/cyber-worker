"""用后台网页（看不见的网页窗口，和 Safari 同一个内核）读一个网页的正文：直接下载读不到时用（网站拦程序、正文靠脚本显示）。
只读公开网页：不带登录状态，不点、不填、不滚（脚本 page_text.js 只取字）。没有外壳（Windows 还没写）就是 None。
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

from cyber_worker.automation.media import headless

SCRIPT = Path(__file__).with_name("page_text.js")
WAIT = 12.0  # 最多等这么久（打开 + 字不再变）


def read(url: str, path: str | None = None, wait: float = WAIT) -> tuple[str, str, str, str] | None:
    """（最终地址, 标题, 正文, 网页原文；原文只有写着价格的才带）；读不到（没外壳、超时、没字）是 None。"""
    title = ""
    with closing(headless.run(url, SCRIPT, wait, path)) as rows:
        for row in rows:
            if row is None:
                continue
            if "text" in row:
                return str(row.get("url") or url), str(row.get("title") or title), str(row["text"]), str(row.get("html") or "")
            title = str(row.get("title") or title)
    return None
