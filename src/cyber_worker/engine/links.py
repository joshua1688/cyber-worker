"""链接识别与补全（linkify + URL fixup），规则照 linkify-it 和浏览器地址栏的通行做法：

- 带协议头的（http:// https://）照原样认；没协议头的（fuzzy link）只认「域名.顶级域」：
  `www.` 开头、或带路径 / 端口 / 查询、或顶级域是通用的（com、net、org…）。两个字母的国家域名
  不带路径时不认，免得 `main.py`、`readme.md` 这种文件名被当成网址。
- 前面紧挨着字母数字、`@`、`.`、`/` 的不算（邮箱、已有链接的一部分）。
- 链接在空白、中文字和全角标点处结束；末尾的 `.,;:!?` 和没配对的右括号不算链接。
- 补协议头用 https://（浏览器默认先试 HTTPS）。

用户的原话不改：只在程序要认链接、交给模型和下载时用补好的那一份。截断丢了后半截的链接补不回来。
"""
from __future__ import annotations

import re

GENERIC_TLDS = ("com|net|org|edu|gov|biz|info|pro|name|shop|top|xyz|vip|site|app|dev|live|video|link|online|"
                "cloud|club|store|tech|fun|art|asia|mobi")
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = rf"(?:{_LABEL}\.)+(?P<tld>[a-z]{{2,}})"
_TAIL = r"(?P<tail>(?::\d{1,5})?(?:[/?#][^\s　-〿㐀-鿿＀-￯<>\"'`]*)?)"
_LINK = re.compile(rf"(?<![A-Za-z0-9_@./-])(?P<scheme>https?://|//)?(?P<host>{_HOST}){_TAIL}", re.I)
_GENERIC = set(GENERIC_TLDS.split("|"))
_CLOSE = {")": "(", "]": "[", "}": "{"}


def _trim(url: str) -> str:
    """去掉末尾的句末标点和没配对的右括号。"""
    while url:
        last = url[-1]
        if not (last in ".,;:!?" or (last in _CLOSE and url.count(last) > url.count(_CLOSE[last]))):
            break
        url = url[:-1]
    return url


def find_links(text: str) -> list[tuple[int, int, str]]:
    """文字里的每个链接：(开始, 结束, 补好协议头的网址)。"""
    out = []
    for m in _LINK.finditer(text):
        scheme, host, tail = m.group("scheme") or "", m.group("host"), m.group("tail")
        if scheme.lower() not in ("http://", "https://"):
            tld = m.group("tld").lower()
            if not (host.lower().startswith("www.") or tail or tld in _GENERIC):
                continue  # 不像网址（文件名、缩写）
        raw = _trim(m.group(0))
        url = raw if scheme.lower() in ("http://", "https://") else "https://" + raw.removeprefix("//")
        out.append((m.start(), m.start() + len(raw), url))
    return out


def complete_links(text: str) -> str:
    """链接补上协议头；紧贴着后面文字的链接隔一个空格，好认出到哪结束。别的字原样不动。"""
    parts, at = [], 0
    for start, end, url in find_links(text):
        parts += [text[at:start], url]
        if end < len(text) and text[end].isalnum():
            parts.append(" ")
        at = end
    return "".join(parts) + text[at:]
