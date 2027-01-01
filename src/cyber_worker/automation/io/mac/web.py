"""网页：正文从哪开始、交给哪个浏览器打开、哪些链接是文件、关键句在控件文字里的位置。"""

from __future__ import annotations

import re
import subprocess
import unicodedata
import urllib.parse
from pathlib import Path

from Foundation import NSAppleEventDescriptor

from cyber_worker.automation.io.mac import ax


def web_page(window):
    """窗口里正在显示的网页（地址是 http(s) 的那一块，浏览器自己的地址栏也是网页，不算）。"""
    stack, seen = [window], 0
    while stack and seen < CONTENT_NODES:
        element, seen = stack.pop(), seen + 1
        role = ax.attr(element, "AXRole")
        if role == "AXWebArea":
            url = str(ax.attr(element, "AXURL") or "")
            if url.startswith(("http://", "https://")):
                return element
            continue
        stack.extend(reversed(ax.children(element, role)))
    return None


def content_start(page):
    """网页正文从哪开始：先看网页标的「正文」（main 区域），没标就用级别最高的第一个标题。都没有就是 None。"""
    stack, seen, heading, level = [page], 0, None, 99
    while stack and seen < CONTENT_NODES:
        element, seen = stack.pop(), seen + 1
        role = ax.attr(element, "AXRole")
        if ax.attr(element, "AXSubrole") == "AXLandmarkMain":
            return element
        if role == "AXHeading":
            n = ax.attr(element, "AXValue")
            n = n if isinstance(n, int) and n > 0 else 6
            if n < level:
                heading, level = element, n
        stack.extend(reversed(ax.attr(element, "AXChildren") or []))
    return heading


def four(code: str) -> int:
    return int.from_bytes(code.encode(), "big")


def open_url_in(pid: int, url: str) -> bool:
    """把网址交给指定进程（系统的「打开网址」事件 GURL，和点链接时系统发的一样），不经过「按程序名找」。
    发出去了返回 True。"""
    try:
        target = NSAppleEventDescriptor.descriptorWithProcessIdentifier_(pid)
        event = NSAppleEventDescriptor.appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(
            four("GURL"), four("GURL"), target, -1, 0)
        event.setParamDescriptor_forKeyword_(NSAppleEventDescriptor.descriptorWithString_(url), four("----"))
        _reply, error = event.sendEventWithOptions_timeout_error_(GURL_NO_REPLY, GURL_TIMEOUT, None)
    except Exception:  # noqa: BLE001 —— 发不出去就退回 open 命令
        return False
    return error is None


def collapse_spaces(text: str) -> str:
    return " ".join(text.split())


QUOTE_PIECE = 10  # 整句对不上时，至少这么多个字连着对得上才算找到（取最长的那一段）


QUOTE_PART = 0.5  # 而且至少是整句的这么多


def skeleton(text: str) -> tuple[str, list[int]]:
    """只留字和数字（全角半角、大小写一样；空白、标点都不算），和每个字在原文里的位置：
    模型抄的原句常把弯引号写成直的、「...」写成「…」、换了空格，这些不该让它对不上。"""
    out, where = [], []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch).casefold():
            if c.isalnum():
                out.append(c)
                where.append(i)
    return "".join(out), where


def quote_span(text: str, quote: str) -> tuple[int, int] | None:
    """关键句在控件文字里的位置（UTF-16 开头, 长度）：先原样找，再只比字和数字找（空白、标点、全角半角的差别不算）；
    整句还是对不上（模型改了几个字、句子被截断）就取连着对得上的最长一段（够长才算）。找不到是 None。"""
    units = lambda x: len(x.encode("utf-16-le")) // 2  # noqa: E731
    at = text.find(quote)
    if at >= 0:
        return units(text[:at]), units(quote)
    bones, where = skeleton(text)
    want, _ = skeleton(quote)
    if not want or not bones:
        return None
    lo, n = bones.find(want), len(want)
    if lo < 0:
        from difflib import SequenceMatcher
        m = SequenceMatcher(None, bones, want, autojunk=False).find_longest_match(0, len(bones), 0, len(want))
        if m.size < max(QUOTE_PIECE, len(want) * QUOTE_PART):
            return None
        lo, n = m.a, m.size
    start, end = where[lo], where[lo + n - 1] + 1
    return units(text[:start]), units(text[start:end])


SAFARI = "com.apple.Safari"


def host_of(url: str) -> str:
    """网址的主机名（小写，去掉 www.）：比的是同一个网站，不管路径和参数。"""
    host = (urllib.parse.urlsplit(url.strip()).hostname or "") if url.strip() else ""
    return host.removeprefix("www.")


OWN_BROWSER, OWN_BROWSER_NAME = "com.cyberworker.browser", "浏览器"


browser_app: Path | None = None  # 助手自己的浏览器（studio/cover 编的 .app）；没编好就退回 Safari


def use_browser(app: Path | None) -> None:
    """打开网址用助手自己的浏览器（不碰用户的浏览器；记住登录状态，不留上次的网页）。工作室编好以后告诉这里。"""
    global browser_app
    browser_app = app


def browser() -> tuple[str, Path | None]:
    """打开网址用哪个浏览器：(bundle id, 自己的浏览器的 .app；用 Safari 时是 None)。
    Safari 是退路：它的网页内容读得到控件（Chrome 不改启动设定读不到）。"""
    if browser_app is not None and (browser_app / "Contents/MacOS").is_dir():
        return OWN_BROWSER, browser_app
    return SAFARI, None


# 打开网址事件：不要回信（kAENoReply 0x1）、不弹窗（kAENeverInteract 0x10）。标志写错对方会照样回信；
# 这个进程没有收事件的消息循环，回信攒满几封以后，对方每回一封要卡 2 分钟
GURL_NO_REPLY, GURL_TIMEOUT = 0x1 | 0x10, 5.0


CONTENT_NODES = 3000  # 找正文最多看多少个控件


DOWNLOAD_WORD = re.compile(r"^\s*(?:下载|download|保存|save)", re.I)  # 以它开头：「下载 1」「Download PDF」，不是「某某下载器」


MEDIA_QUERY = re.compile(r"mime_type=(?:video|audio)|[?&](?:response-content-disposition|attachment)=", re.I)


def downloadable(url: str, label: str = "") -> bool:
    """链接下下来是文件：网址是文件（有文件后缀、视频播放列表、写明是视频 / 附件），或者链接上的字以「下载」开头。
    普通网页（没有后缀、.html、.php …）不算。"""
    from cyber_worker.automation.media.browser_downloads import KINDS
    path = urllib.parse.urlparse(url).path.lower()
    ext = "." + path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
    if (ext and any(ext in exts for exts in KINDS.values())) or path.endswith(".m3u8") or MEDIA_QUERY.search(url):
        return True
    return bool(DOWNLOAD_WORD.search(label)) and ext not in (".html", ".htm", ".php", ".asp", ".aspx", ".jsp")


def tell_browser(url: str) -> None:
    """给助手自己的浏览器发一条指令（cwbrowser://…，由 application(_:open:) 收）。"""
    _, app = browser()
    if app is not None:
        subprocess.run(["open", "-g", "-a", str(app), url], capture_output=True)
