"""上网查（engine/ports/web.py 的实现）：搜索走 DuckDuckGo；读网页直接下载 HTML 取正文。只用标准库。"""
from cyber_worker.infra.web.lookup import HttpWebLookup

__all__ = ["HttpWebLookup"]
