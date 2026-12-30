"""照抓到的请求再发一次：同样的请求头（登录状态、来源页），响应照代理抓到的一样存进记录。

`send` 什么请求都发。`refused` 只给自动翻页用（net_more、read_all 会改参数连发好几页）：看得出会改东西的不拿来翻页。
用户点名要重放的一条走 `resend`，不看它。"""

from __future__ import annotations

import http.client
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from cyber_worker.automation.netcap import paging
from cyber_worker.automation.netcap.decode import DECODABLE
from cyber_worker.automation.netcap.model import Exchange

TIMEOUT = 20
BODY_MAX = 16 << 20
NO_REPLY = "发出去了，没等到完整的回复"
DROP = {"host", "content-length", "connection", "proxy-connection", "keep-alive", "transfer-encoding", "te",
        "upgrade", "accept-encoding", "if-none-match", "if-modified-since",
        "content-encoding"}  # 正文已经解开、改过：不压缩发  # 缓存头去掉：要拿到新正文，不要 304


READ_METHODS = {"GET", "HEAD"}
# 路径里出现这些词：这个接口是改东西的（加、删、改、发、赞、关注……）
WRITE_VERBS = {"add", "create", "delete", "del", "remove", "update", "edit", "modify", "set", "save",
               "send", "submit", "publish", "upload", "like", "unlike", "digg", "thumb", "follow", "unfollow",
               "subscribe", "vote", "action", "share", "report", "pay", "buy", "order", "checkout", "login", "logout",
               "register", "signup", "signin", "bind", "favorite", "collect", "coin", "triple", "block", "mute"}
# 请求正文里有这些字段（非空的字）：是要发出去的内容，不是查询条件
WRITE_FIELDS = {"content", "text", "message", "msg", "comment", "reply_content", "body", "title", "desc",
                "description", "password", "passwd", "pwd", "captcha", "sms_code", "verify_code", "phone", "email"}
GRAPHQL_WRITE = re.compile(r"^\s*(mutation|subscription)\b", re.I)
# 请求头里的签名（改了翻页参数，签名就对不上）
SIGNED_HEADERS = {"x-s", "x-t", "x-s-common", "x-bogus", "x-signature", "x-sign", "sign", "signature",
                  "x-tt-params", "x-argus", "x-gorgon", "x-ladon", "x-khronos", "x-zse-96", "x-zst-81"}
_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


def signed_by_headers(headers: list[tuple[str, str]]) -> bool:
    return any(k.lower() in SIGNED_HEADERS for k, _ in headers)


def _words(text: str) -> set[str]:
    """路径、操作名拆成小写词（kebab / snake / camelCase 都拆开）。"""
    return {w.lower() for part in re.split(r"[/_\-.]+", text) for w in _WORD.findall(part)}


def _json_writes(data: object, depth: int = 0) -> str:
    """JSON 正文里要发出去的字段名（没有是 ""）；GraphQL 的 query 文本本身不算。"""
    if depth > 4:
        return ""
    if isinstance(data, list):
        return next((w for x in data[:20] if (w := _json_writes(x, depth + 1))), "")
    if not isinstance(data, dict):
        return ""
    for k, v in data.items():
        key = str(k).lower()
        if key in WRITE_FIELDS and isinstance(v, str) and v.strip():
            return key
        if isinstance(v, (dict, list)) and (w := _json_writes(v, depth + 1)):
            return w
    return ""


def refused(method: str, url: str, body: bytes, mime: str) -> str:
    """这条请求能不能拿来自动翻页（只读数据才行）：不能就说为什么，能是 ""。"""
    method = method.upper()
    if method in READ_METHODS:
        return ""
    if method != "POST":
        return f"这是 {method} 请求，会改东西"
    path = urllib.parse.urlsplit(url).path
    if verb := _words(path) & WRITE_VERBS:
        return f"接口路径里有「{sorted(verb)[0]}」，像是会改东西的请求"
    kind = paging.body_kind(body, mime)
    if kind == paging.JSON:
        try:
            data = json.loads(body)
        except ValueError:  # 标着 JSON 却读不出（压缩过、坏了）：不知道会不会改东西，不重放
            return "请求正文认不出是查询条件"
        ops = data if isinstance(data, list) else [data]
        for op in ops[:20]:
            if not isinstance(op, dict):
                continue
            q, name = op.get("query"), str(op.get("operationName") or "")
            if isinstance(q, str) and GRAPHQL_WRITE.match(q):
                return "这是 GraphQL 的 mutation，会改东西"
            if name and (verb := _words(name) & WRITE_VERBS):
                return f"GraphQL 操作「{name}」像是会改东西"
            if w := _json_writes({k: v for k, v in op.items() if k != "query"}):
                return f"请求正文里有要发出去的「{w}」"
        return ""
    if kind == paging.FORM:
        pairs = urllib.parse.parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True)
        w = next((k for k, v in pairs if k.lower() in WRITE_FIELDS and v.strip()), "")
        return f"请求正文里有要发出去的「{w}」" if w else ""
    return "" if not body else "请求正文认不出是查询条件"


def _context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


_CTX = _context()


def get(url: str, headers: list[tuple[str, str]]) -> Exchange:
    """发一次 GET，返回和代理抓到的一样的 Exchange（出错写在 error 里）。"""
    return send("GET", url, headers)


def send(method: str, url: str, headers: list[tuple[str, str]], body: bytes = b"") -> Exchange:
    """照给的请求头发一次，不重试（Content-Length 按正文重算）。没等到回复和没发出去分开说：前一种可能已经做成了。"""
    method = method.upper()
    sent = [(k, v) for k, v in headers if k.lower() not in DROP and not k.startswith(":")]
    sent.append(("Accept-Encoding", ", ".join(sorted(e for e in DECODABLE if e and e != "x-gzip" and e != "identity"))))
    data = body if body or method not in READ_METHODS else None
    req = urllib.request.Request(url, data=data, method=method, headers=dict(sent))
    ex = Exchange(id=uuid.uuid4().hex[:16], started=time.time(), method=method, url=url, req_headers=sent,
                  req_body=data or b"", req_size=len(data or b""))
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=_CTX) as r:  # 只重放抓到的 http(s) 地址
            body = r.read(BODY_MAX + 1)
            ex.status, ex.reason = r.status, r.reason
            ex.resp_headers = list(r.headers.items())
    except urllib.error.HTTPError as e:
        body = e.read(BODY_MAX + 1)
        ex.status, ex.reason, ex.resp_headers = e.code, str(e.reason), list(e.headers.items())
    except (urllib.error.URLError, ValueError, http.client.InvalidURL) as e:
        ex.error, ex.ended = f"没发出去：{e}"[:200], time.time()
        return ex
    except (OSError, http.client.HTTPException) as e:  # 连上、发完以后才断的
        ex.error, ex.ended = f"{NO_REPLY}：{e}"[:200], time.time()
        return ex
    ex.truncated = len(body) > BODY_MAX
    ex.resp_body = body[:BODY_MAX]
    ex.resp_size = len(body)
    ex.ended = time.time()
    return ex
