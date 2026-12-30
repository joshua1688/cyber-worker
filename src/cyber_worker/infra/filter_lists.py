"""广告 / 统计过滤规则（EasyList 这类）：运行时下载到 user_data，过期了再下（规则自己写着几天过期，一般 4–6 天）。

规则是别人维护的公开列表（GPL / CC BY-SA），不放进代码仓库，像 uBlock Origin 一样用的时候下。
"""

from __future__ import annotations

import time
import urllib.request
from pathlib import Path

from cyber_worker.automation.netcap.filters import FilterSet

# 名字 → 下载地址（前面的不通就用后面的镜像）
LISTS: dict[str, tuple[str, ...]] = {
    "easylist": ("https://easylist.to/easylist/easylist.txt",
                 "https://ublockorigin.github.io/uAssets/thirdparties/easylist.txt"),
    "easyprivacy": ("https://easylist.to/easylist/easyprivacy.txt",
                    "https://ublockorigin.github.io/uAssets/thirdparties/easyprivacy.txt"),
    "easylistchina": ("https://easylist-downloads.adblockplus.org/easylistchina.txt",),
}
MAX_AGE = 4 * 86400   # 秒：比这旧就重新下
TIMEOUT = 30
AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)"


def _looks_right(text: str) -> bool:
    head = text[:400]
    return "[Adblock" in head or "! Title" in head


def _download(urls: tuple[str, ...]) -> str | None:
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENT})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                text = r.read().decode("utf-8", errors="ignore")
        except OSError:
            continue
        if _looks_right(text):
            return text
    return None


def refresh(folder: Path, max_age: float = MAX_AGE, download=_download) -> list[str]:
    """缺的、过期的重新下（下不到就留着旧的）。回下好了的名字。"""
    folder.mkdir(parents=True, exist_ok=True)
    got = []
    for name, urls in LISTS.items():
        path = folder / f"{name}.txt"
        if path.exists() and time.time() - path.stat().st_mtime < max_age:
            continue
        text = download(urls)
        if text is None:
            continue
        tmp = path.with_suffix(".part")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
        got.append(name)
    return got


def load(folder: Path) -> FilterSet:
    """把下好的几份读进来（没有就是空的）。"""
    rules = FilterSet()
    for name in LISTS:
        path = folder / f"{name}.txt"
        if path.exists():
            rules.add(path.read_text(encoding="utf-8", errors="ignore"))
    return rules
