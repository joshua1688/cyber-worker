"""安卓应用市场：按名字找安装包（豌豆荚：给直接的下载地址），开发公司和大小用另一家（应用宝）核对。
应用宝页面上的下载地址是它自己的客户端，不能拿来装，这里只读它写的开发公司、大小。"""
from __future__ import annotations

import html as html_lib
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cyber_worker.engine.app_install import Listing
from cyber_worker.engine.ports.web import WebUnavailable
from cyber_worker.infra import fetch
from cyber_worker.infra.web.lookup import UA, decode, get

NAME = "豌豆荚"
SEARCH = "https://www.wandoujia.com/search?key={}"
PACKAGE_URL = "https://www.wandoujia.com/apps/{}/download/dot?ch=detail_normal_dl"
CHECK = "https://sj.qq.com/appdetail/{}"
HOSTS = ("wandoujia.com", "25pp.com")
SHOWN = 4
TIMEOUT = 15
ROW = re.compile(r"<[^>]*\bdata-app-id=\"(\d+)\"[^>]*>")
ATTR = {k: re.compile(rf"\bdata-(?:app-)?(?:{k})=\"([^\"]*)\"") for k in ("pn|pname", "name")}
NEXT_DATA = re.compile(r"<script[^>]*id=\"__NEXT_DATA__\"[^>]*>(.*?)</script>", re.S)


def parse_search(text: str) -> list[tuple[str, str, str]]:
    """搜索结果：（编号, 应用名, 包名），按页面上的先后，同一个包只留一次。"""
    out: dict[str, tuple[str, str, str]] = {}
    for m in ROW.finditer(text):
        package, name = (html_lib.unescape(a.group(1)) if (a := ATTR[k].search(m[0])) else "" for k in ("pn|pname", "name"))
        if package and package not in out:
            out[package] = (m[1], name or package, package)
    return list(out.values())


def parse_check(text: str, package: str) -> tuple[str, int]:
    """（开发公司, 大小）；没有这个应用是 ("", 0)。"""
    found = NEXT_DATA.search(text)
    if found is None:
        return "", 0
    stack = [json.loads(found[1])]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            if package in (x.get("pkg_name"), x.get("pkgName")) and x.get("developer"):
                size = str(x.get("apk_size") or "")
                return str(x["developer"]), int(size) if size.isdigit() else 0
            stack += x.values()
        elif isinstance(x, list):
            stack += x
    return "", 0


def _open(url: str, first: int, last: int):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Range": f"bytes={first}-{last}"}),
                                  timeout=TIMEOUT)


def _span(url: str) -> tuple[str, int]:
    """（跳转以后的地址, 文件多大）；不支持只取一段的、不是文件的是 0。"""
    try:
        with _open(url, 0, 0) as r:
            total = (r.headers.get("Content-Range") or "").rpartition("/")[2]
            return r.geturl(), int(total) if total.isdigit() else 0
    except (OSError, ValueError):
        return url, 0


class AppMarket:
    name = NAME

    def search(self, name: str) -> list[Listing]:
        """连不上抛 WebUnavailable；没有就是空列表。"""
        _url, ctype, body = get(SEARCH.format(urllib.parse.quote(name)))
        rows = parse_search(decode(body, ctype))[:SHOWN]
        with ThreadPoolExecutor(max(1, len(rows))) as pool:
            return list(pool.map(self._listing, rows))

    def _listing(self, row: tuple[str, str, str]) -> Listing:
        number, name, package = row
        url = PACKAGE_URL.format(number)
        developer, listed = self._check(package)
        return Listing(name, package, url, _span(url)[1], developer, listed, NAME)

    @staticmethod
    def _check(package: str) -> tuple[str, int]:
        try:
            _url, ctype, body = get(CHECK.format(urllib.parse.quote(package)))
            return parse_check(decode(body, ctype), package)
        except (WebUnavailable, ValueError):
            return "", 0

    @staticmethod
    def owns(url: str) -> bool:
        host = urllib.parse.urlparse(url).hostname or ""
        return any(host == h or host.endswith("." + h) for h in HOSTS)

    @staticmethod
    def signer(url: str, read_signer: Callable[[Callable[[int, int], bytes], int], str]) -> str:
        """那边的包是谁签的名，只取签名那一段；读不到是空的。"""
        real, size = _span(url)
        if not size:
            return ""

        def read(at: int, n: int) -> bytes:
            with _open(real, at, at + n - 1) as r:
                return r.read(n)
        try:
            return read_signer(read, size)
        except (OSError, ValueError):
            return ""

    @staticmethod
    def download(url: str, to: Path, progress: Callable[[int], None], stop: Callable[[], bool]) -> Path:
        return fetch.download(url, to, progress, stop)
