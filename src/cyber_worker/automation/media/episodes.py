"""一个网页列着一部剧的很多集：从网页源码里按集数找那一集的地址（episode list extraction）。

认两种写法：资源站的「第150集$https://….m3u8」（名字和地址用 $ 隔开），和文字是「第150集」的链接
（链接可能直接是视频，也可能是那一集的播放页）。"""

from __future__ import annotations

import html as html_lib
import re
import urllib.parse

_NUMBER = r"(?:第\s*0*(\d+)\s*[集话話回期]|(?:EP?|Episode)\s*0*(\d+))"
_LISTED = re.compile(_NUMBER + r"[^$<>\"'\n]{0,20}\$\s*(https?://[^\s\"'<>#$]+)", re.I)
_LINK = re.compile(r"""<a\b[^>]*?\bhref\s*=\s*["']\s*([^"']+?)\s*["'][^>]*>(.*?)</a>""", re.I | re.S)
_ONLY_NUMBER = re.compile(_NUMBER + r"(?:\s*(?:完结|完|终))?", re.I)
_TAG = re.compile(r"<[^>]+>")


def episodes_of(html: str, base: str) -> dict[int, str]:
    """{第几集: 地址}，按网页上的顺序；同一集有好几条线路时用第一条。写着地址的优先于链接。"""
    text = html_lib.unescape(html.replace("\\/", "/"))
    out: dict[int, str] = {}
    for m in _LISTED.finditer(text):
        out.setdefault(int(m[1] or m[2]), m[3])
    if out:
        return out
    for m in _LINK.finditer(text):
        n = _ONLY_NUMBER.fullmatch(" ".join(_TAG.sub("", m[2]).split()))
        url = urllib.parse.urljoin(base, m[1])
        if n and url.startswith(("http://", "https://")):
            out.setdefault(int(n[1] or n[2]), url)
    return out


def span(found: dict[int, str]) -> str:
    """网页上有哪些集，说给人看：「第 1–1180 集」。"""
    low, high = min(found), max(found)
    return f"第 {low} 集" if low == high else f"第 {low}–{high} 集"


_IN_TITLE = re.compile(r"第\s*0*(\d+)\s*[集话話回期巻卷]|(?<![A-Za-z])(?:EP?|Episode)\s*\.?\s*0*(\d+)|[#＃]\s*0*(\d+)", re.I)


def numbers_of(eps: list[tuple[str, str]]) -> list[int]:
    """一部剧的各集 (标题, 下载时间) → 各是第几集。标题里多半写着集数的照标题，没写的、重号的接在最后面；
    多半没写的按下载的先后排 1、2、3…。"""
    found = [int(next(g for g in m.groups() if g)) if (m := _IN_TITLE.search(title)) else 0 for title, _ in eps]
    by_time = sorted(range(len(eps)), key=lambda i: (eps[i][1], eps[i][0]))
    out = [0] * len(eps)
    if sum(n > 0 for n in found) * 2 > len(eps):
        taken: set[int] = set()
        for i in by_time:
            if found[i] and found[i] not in taken:
                out[i] = found[i]
                taken.add(found[i])
    rest = max(out, default=0)
    for i in by_time:
        if not out[i]:
            rest += 1
            out[i] = rest
    return out
