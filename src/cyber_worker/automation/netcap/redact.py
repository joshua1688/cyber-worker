"""交出去（给模型看、导出 HAR、页面显示）之前遮掉登录凭证：本机存的是完整的（重放要用）。"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cyber_worker.automation.netcap.model import Headers

HEADERS = {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-csrf-token", "x-xsrf-token",
           "x-auth-token", "x-api-key", "api-key", "x-access-token", "x-session-id", "x-amz-security-token"}
PARAM = re.compile(r"(token|secret|password|passwd|session|sessid|auth|api_?key|access_?key|signature|^sign$|"
                   r"^sig$|ticket|csrf|credential)", re.I)
MASK = "（已遮住）"


def headers(h: Headers) -> Headers:
    return [(k, MASK if k.lower() in HEADERS else v) for k, v in h]


def url(u: str) -> str:
    parts = urlsplit(u)
    if not parts.query:
        return u
    q = [(k, MASK if PARAM.search(k) else v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    return urlunsplit(parts._replace(query=urlencode(q, safe="（）")))
