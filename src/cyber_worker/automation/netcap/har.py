"""导出成 HAR 1.2（浏览器开发者工具、Fiddler、Charles 都能打开）。登录凭证遮掉。"""

from __future__ import annotations

import base64
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlsplit

from cyber_worker.automation.netcap import redact

TEXTY = ("json", "xml", "html", "text", "javascript", "css", "x-www-form-urlencoded")


def _pairs(h: list) -> list[dict]:
    return [{"name": k, "value": v} for k, v in h]


def _content(body: bytes | None, mime: str) -> dict:
    if body is None:
        return {"size": 0, "mimeType": mime}
    if any(t in mime for t in TEXTY):
        return {"size": len(body), "mimeType": mime, "text": body.decode("utf-8", "replace")}
    return {"size": len(body), "mimeType": mime, "text": base64.b64encode(body).decode(), "encoding": "base64"}


def to_har(details: list[dict], body_of: Callable[[str], bytes | None],
           request_body_of: Callable[[str], bytes | None], version: str = "1.0") -> dict:
    """details：存储里的 detail()（带请求 / 响应头）。"""
    entries = []
    for d in details:
        url = redact.url(d["url"])
        req_h, resp_h = redact.headers(d.get("req_headers") or []), redact.headers(d.get("resp_headers") or [])
        req_body = request_body_of(d["id"])
        req: dict = {"method": d["method"], "url": url, "httpVersion": "HTTP/1.1", "cookies": [], "headers": _pairs(req_h),
                     "queryString": _pairs(parse_qsl(urlsplit(url).query, keep_blank_values=True)),
                     "headersSize": -1, "bodySize": d.get("req_size") or 0}
        if req_body:
            mime = next((v for k, v in req_h if k.lower() == "content-type"), "")
            req["postData"] = {"mimeType": mime, "text": req_body.decode("utf-8", "replace")}
        ms = max(0.0, (d.get("ended") or d["started"]) - d["started"]) * 1000
        entries.append({
            "startedDateTime": datetime.fromtimestamp(d["started"], UTC).isoformat(timespec="milliseconds"),
            "time": round(ms, 1), "request": req,
            "response": {"status": d.get("status") or 0, "statusText": d.get("reason") or "", "httpVersion": "HTTP/1.1",
                         "cookies": [], "headers": _pairs(resp_h), "content": _content(body_of(d["id"]), d.get("mime") or ""),
                         "redirectURL": next((v for k, v in resp_h if k.lower() == "location"), ""),
                         "headersSize": -1, "bodySize": d.get("size") or 0},
            "cache": {}, "timings": {"send": 0, "wait": round(ms, 1), "receive": 0},
            "_resourceType": d.get("kind") or "", "_siteKind": d.get("site_kind") or "", "_content": d.get("content") or "",
        })
    return {"log": {"version": "1.2", "creator": {"name": "Cyber Worker", "version": version}, "entries": entries}}
