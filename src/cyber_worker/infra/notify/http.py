"""渠道共用的 HTTP JSON 调用（标准库 urllib）；错误统一成 NotifyError，消息是给用户看的一句话。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from cyber_worker.engine.ports.notify import Notice, NotifyError

TIMEOUT = 10
UA = "cyber-worker"


def call(method: str, url: str, body: dict | None = None, headers: dict | None = None, timeout: float = TIMEOUT) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        if e.code in (401, 403):
            raise NotifyError("密钥不对或没有权限：检查填的几项是不是复制全了") from e
        if e.code == 404:
            raise NotifyError("地址不对（404）：检查填的地址或 ID") from e
        raise NotifyError(f"平台返回错误 {e.code}：{detail}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise NotifyError("连不上这个平台：检查网络") from e
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def plain(notice: Notice) -> str:
    """纯文本消息：标题一行，正文、链接各一行。"""
    lines = [notice.title]
    if notice.text:
        lines.append(notice.text)
    if notice.link:
        lines.append(notice.link)
    return "\n".join(lines)
