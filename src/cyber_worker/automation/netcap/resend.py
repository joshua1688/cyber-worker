"""重放一条抓到的请求（request replay）：用户点名要发的，什么方法、什么接口都发，不按读写拦。

两件事在发之前做，都是纯函数：
- 换新凭证（correlation）：登录 Cookie、防伪令牌会过期，用同一个域名最近一次请求里的；正文、地址里抄了旧 Cookie 值的
  （double-submit CSRF）一起换。
- 照要求改（edit and resend）：地址、方法、请求头、正文，或只改几个字段。
只发一次，不自动重试：会改东西的请求重发一遍可能就做了两遍。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from cyber_worker.automation.netcap import paging
from cyber_worker.automation.netcap.model import Headers, header

# 跟着登录状态变的请求头：换成最近一次的
CREDENTIALS = ("authorization", "x-csrf-token", "x-xsrf-token", "x-csrftoken", "csrf-token", "x-auth-token",
               "x-access-token", "x-session-id")
TOKEN_MIN = 8  # 短的值（0、zh、true）到处都是，不当令牌换


@dataclass
class Draft:
    """要发出去的一条请求。"""
    method: str
    url: str
    headers: Headers
    body: bytes = b""


@dataclass
class Edit:
    """要改的地方；没写的照抓到的。"""
    method: str = ""
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)   # 值是空的 = 去掉这个头
    body: str | None = None
    fields: dict[str, object] = field(default_factory=dict)  # 地址参数或正文字段（JSON 里一层层用点隔开）

    def __bool__(self) -> bool:
        return bool(self.method or self.url or self.headers or self.body is not None or self.fields)


def _cookies(value: str) -> dict[str, str]:
    pairs = (p.strip().partition("=") for p in value.split(";") if "=" in p)
    return {k: v for k, _, v in pairs}


def _swap(text: str, old: str, new: str) -> str:
    """换掉旧值，写成网址编码的也换。"""
    return text.replace(old, new).replace(quote(old, safe=""), quote(new, safe=""))


def refresh(d: Draft, latest: list[Headers]) -> tuple[Draft, list[str]]:
    """凭证换成最近的：latest 是同一个域名更晚的请求头，新的在前。返回（换好的, 换了哪些头）。"""
    headers = list(d.headers)
    changed: list[str] = []
    swaps: dict[str, str] = {}  # 旧值 → 新值：正文、地址里抄了的也要换
    for name in ("cookie", *CREDENTIALS):
        old = header(headers, name)
        new = next((v for h in latest if (v := header(h, name))), "")
        if not old or not new or old == new:
            continue
        if name == "cookie":
            before, after = _cookies(old), _cookies(new)
            swaps |= {v: after[k] for k, v in before.items() if len(v) >= TOKEN_MIN and after.get(k, v) != v}
            new = "; ".join(f"{k}={v}" for k, v in {**before, **after}.items())
        elif len(old) >= TOKEN_MIN:
            swaps[old] = new
        headers = [(k, new if k.lower() == name else v) for k, v in headers]
        changed.append(name)
    url, body = d.url, d.body
    for old, new in swaps.items():
        url = _swap(url, old, new)
        headers = [(k, v if k.lower() == "cookie" else _swap(v, old, new)) for k, v in headers]
        try:
            body = _swap(body.decode("utf-8"), old, new).encode()
        except UnicodeDecodeError:  # 二进制正文（protobuf 这类）带着长度，换了就坏
            pass
    return replace(d, url=url, headers=headers, body=body), changed


def _like(old: object, new: object) -> object:
    """新值照原来的类型写：原来是数字，给的 "3" 就写 3。"""
    if isinstance(old, int) and not isinstance(old, bool) and isinstance(new, str):
        try:
            return int(new)
        except ValueError:
            return new
    return str(new) if isinstance(old, str) and not isinstance(new, (dict, list, bool, type(None))) else new


def _set_json(data: object, path: list[str], value: object) -> bool:
    """照路径改 JSON 里已有的字段，改到了是 True。"""
    for key in path[:-1]:
        if isinstance(data, dict) and key in data:
            data = data[key]
        elif isinstance(data, list) and key.isdigit() and int(key) < len(data):
            data = data[int(key)]
        else:
            return False
    last = path[-1]
    if isinstance(data, dict) and last in data:
        data[last] = _like(data[last], value)
        return True
    if isinstance(data, list) and last.isdigit() and int(last) < len(data):
        data[int(last)] = _like(data[int(last)], value)
        return True
    return False


def _text(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _set_pair(pairs: list[tuple[str, str]], key: str, value: object) -> bool:
    hit = [i for i, (k, _) in enumerate(pairs) if k == key]
    for i in hit:
        pairs[i] = (key, _text(value))
    return bool(hit)


def edit(d: Draft, e: Edit) -> tuple[Draft, list[str]]:
    """照要求改。返回（改好的, 没找到的字段）：找不到的不硬加，说出来让人看清字段名。"""
    url, body, missing = e.url or d.url, d.body if e.body is None else e.body.encode(), []
    drop = {k.lower() for k in e.headers}
    headers = [(k, v) for k, v in d.headers if k.lower() not in drop] + [(k, str(v)) for k, v in e.headers.items() if v]
    if e.fields:
        parts = urlsplit(url)
        query = parse_qsl(parts.query, keep_blank_values=True)
        kind = paging.body_kind(body, header(headers, "content-type"))
        data: object = None
        form: list[tuple[str, str]] = []
        if kind == paging.JSON:
            try:
                data = json.loads(body)
            except ValueError:
                kind = ""
        elif kind == paging.FORM:
            form = parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True)
        in_query = in_body = False
        for key, value in e.fields.items():
            if _set_pair(query, key, value):
                in_query = True
            elif (kind == paging.FORM and _set_pair(form, key, value)) or \
                    (kind == paging.JSON and (_set_json(data, [key], value) or _set_json(data, key.split("."), value))):
                in_body = True
            else:
                missing.append(key)
        if in_query:
            url = urlunsplit(parts._replace(query=urlencode(query)))
        if in_body:
            body = urlencode(form).encode() if kind == paging.FORM else \
                json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return Draft((e.method or d.method).upper(), url, headers, body), missing
