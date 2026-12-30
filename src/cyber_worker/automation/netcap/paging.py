"""接口的翻页（分页 API）：从一次响应看出后面还有没有、怎么要下一页，算出下一页的请求（地址和正文）。

常见三种：游标（cursor / next / offset 字符串，响应里给下一个）、页码（pn / page，加一）、偏移（offset / start，加条数）。
翻页字段可以在地址的查询参数里，也可以在 POST 的请求正文里（JSON，含 GraphQL 的 variables；或表单）。
「还有」看 has_more / is_end / next 给没给，或总数比已给的多。都看不出来就是 None：不猜。"""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass

DEPTH = 4
MORE_TRUE = ("has_more", "hasmore", "has_next", "hasnext", "has_next_page", "hasnextpage", "more")
END_TRUE = ("is_end", "isend", "is_last", "islast", "end", "no_more", "nomore", "finished")
NEXT_KEYS = ("next_cursor", "nextcursor", "next_offset", "nextoffset", "cursor_next", "next", "next_token",
             "nexttoken", "next_page_token", "nextpagetoken", "after", "endcursor", "end_cursor", "next_max_id",
             "max_cursor", "next_start", "pagination_str", "offset")
TOTAL_KEYS = ("total", "count", "all_count", "allcount", "total_count", "totalcount", "num_results", "acount",
              "total_number", "totalresults")
CURSOR_PARAMS = ("cursor", "next", "offset", "after", "max_id", "max_cursor", "next_offset", "pagination_str",
                 "page_token", "pagetoken", "next_token", "start_cursor")
PAGE_PARAMS = ("pn", "page", "page_num", "pagenum", "pageno", "page_no", "p", "pageindex", "page_index", "current")
OFFSET_PARAMS = ("start", "offset", "skip", "from")
SIZE_PARAMS = ("ps", "size", "page_size", "pagesize", "limit", "count", "per_page", "perpage", "num", "rows")
SIGNED = re.compile(r"^(w_rid|wts|sign|signature|_signature|x-bogus|a_bogus|msToken|timestamp|_t|t|ts)$", re.I)


URL, JSON, FORM = "url", "json", "form"   # 翻页字段在哪：地址参数 / JSON 正文 / 表单正文


@dataclass
class Paging:
    more: bool                 # 后面还有
    total: int | None          # 接口说的总数（没说是 None）
    got: int                   # 这一页给了几条
    param: str = ""            # 翻页的参数名（地址里的）
    kind: str = ""             # cursor / page / offset
    next_value: str = ""       # 下一页的参数值
    signed: bool = False       # 地址带签名参数：改了参数多半被拒，要让网页自己要（后台网页里滚到底）
    where: str = URL           # 翻页字段在哪（URL / JSON / FORM）
    path: tuple = ()           # JSON 正文里到这个字段的路径（原样的键）；表单、地址里是原样的参数名

    def words(self) -> str:
        total = f"共 {self.total} 条，" if self.total else ""
        how = "（请求带签名：先直接要，网站不认就在后台网页里让网页自己要，慢一点）" if self.signed else ""
        return f"{total}这页 {self.got} 条，后面还有{how}" if self.more else f"{total}这页 {self.got} 条，已经到头"


def _scan(data: object, depth: int = 0) -> dict[str, object]:
    """顶层和下面几层里的标量（键小写；浅层的优先）。"""
    out: dict[str, object] = {}
    if depth > DEPTH or not isinstance(data, dict):
        return out
    nested: list[dict] = []
    for k, v in data.items():
        key = str(k).lower()
        if isinstance(v, dict):
            nested.append(v)
        elif not isinstance(v, list):
            out.setdefault(key, v)
    for v in nested:
        for k, x in _scan(v, depth + 1).items():
            out.setdefault(k, x)
    return out


def _truthy(v: object) -> bool | None:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str) and v.lower() in ("true", "false", "0", "1"):
        return v.lower() in ("true", "1")
    return None


def _int(v: object) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.isdigit():
        return int(v)
    return None


def body_kind(request: bytes | None, mime: str = "") -> str:
    """请求正文是什么：JSON / FORM，空的或认不出是 ""。"""
    if not request:
        return ""
    mime = mime.split(";")[0].strip().lower()
    if mime.endswith("json"):
        return JSON
    if mime == "application/x-www-form-urlencoded":
        return FORM
    if not mime or mime.startswith("text/"):
        try:
            json.loads(request)
            return JSON
        except ValueError:
            return ""
    return ""


def _json_fields(data: object, path: tuple = (), depth: int = 0) -> list[tuple[str, str, tuple]]:
    """JSON 正文里的标量字段：(小写键, 值, 路径)，浅层的在前。"""
    if depth > DEPTH or not isinstance(data, dict):
        return []
    out, nested = [], []
    for k, v in data.items():
        if isinstance(v, dict):
            nested.append((k, v))
        elif isinstance(v, (str, int)) and not isinstance(v, bool):
            out.append((str(k).lower(), str(v), (*path, k)))
    for k, v in nested:
        out += _json_fields(v, (*path, k), depth + 1)
    return out


def fields_of(url: str, request: bytes | None = None, mime: str = "") -> list[tuple[str, str, str, tuple]]:
    """翻页可能用到的字段：(在哪, 小写名, 值, 路径)。地址参数在前，再是请求正文里的。"""
    out = [(URL, k.lower(), v, (k,)) for k, v in
           urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query, keep_blank_values=True)]
    kind = body_kind(request, mime)
    if kind == JSON:
        try:
            data = json.loads(request or b"")
        except ValueError:
            data = None
        out += [(JSON, k, v, path) for k, v, path in _json_fields(data)]
    elif kind == FORM:
        pairs = urllib.parse.parse_qsl((request or b"").decode("utf-8", "replace"), keep_blank_values=True)
        out += [(FORM, k.lower(), v, (k,)) for k, v in pairs]
    return out


def position(url: str, request: bytes | None = None, mime: str = "") -> dict[str, str]:
    """这次请求要的是第几页：翻页字段的值（游标、页码、偏移）；一个都没带就空。"""
    out: dict[str, str] = {}
    for _where, k, v, _path in fields_of(url, request, mime):
        if k in CURSOR_PARAMS or ((k in PAGE_PARAMS or k in OFFSET_PARAMS) and v.isdigit()):
            out.setdefault(k, v)
    return out


def of(url: str, body: bytes | None, got: int, request: bytes | None = None, mime: str = "") -> Paging | None:
    """这次响应的翻页情况；`got` = 这页认出的条数；`request` / `mime` = 请求正文和它的 Content-Type（POST 翻页）。
    不是 JSON、看不出翻页就 None。"""
    try:
        data = json.loads(body or b"")
    except ValueError:
        return None
    flat = _scan(data)
    fields = fields_of(url, request, mime)
    params: dict[str, str] = {}
    place: dict[str, tuple[str, tuple]] = {}
    for where, k, v, path in fields:
        if k not in params:
            params[k], place[k] = v, (where, path)
    signed = any(SIGNED.match(k) for k in params)
    more: bool | None = None
    for k in MORE_TRUE:
        if (t := _truthy(flat.get(k))) is not None:
            more = t
            break
    if more is None:
        for k in END_TRUE:
            if (t := _truthy(flat.get(k))) is not None:
                more = not t
                break
    total = next((n for k in TOTAL_KEYS if (n := _int(flat.get(k))) is not None and n > 0), None)
    nxt = next(((k, str(flat[k])) for k in NEXT_KEYS if isinstance(flat.get(k), (str, int)) and str(flat[k])
                and str(flat[k]) not in ("0", "-1")), None)
    p = Paging(more=bool(more), total=total, got=got, signed=signed)
    cursor_param = next((k for k in CURSOR_PARAMS if k in params), "")
    echo = flat.get(cursor_param) if cursor_param else None
    if not nxt and isinstance(echo, (str, int)) and not isinstance(echo, bool) and str(echo) \
            and str(echo) != str(params[cursor_param]) and str(echo) not in ("0", "-1"):
        nxt = (cursor_param, str(echo))  # 响应用同名字段给下一个游标（请求 cursor=3 → 响应 cursor="54"）
    page_param = next((k for k in PAGE_PARAMS if k in params and str(params[k]).isdigit()), "")
    offset_param = next((k for k in OFFSET_PARAMS if k in params and str(params[k]).isdigit()), "")
    if nxt and (cursor_param or nxt[0] not in ("offset",)):
        p.kind, p.param, p.next_value = "cursor", cursor_param or nxt[0], nxt[1]
    elif page_param:
        p.kind, p.param, p.next_value = "page", page_param, str(int(params[page_param]) + 1)
    elif offset_param and got:
        p.kind, p.param, p.next_value = "offset", offset_param, str(int(params[offset_param]) + got)
    if p.param:
        p.where, p.path = place.get(p.param, (URL, (p.param,)))
    if more is None:  # 没明说：给了下一个游标，或总数比到这页为止的多，算还有
        seen = got * (int(params[page_param]) if page_param else 1)
        more = bool(nxt) or (total is not None and total > seen)
        p.more = more
    if not p.param:
        return p if p.more or total else None
    return p


def next_request(url: str, request: bytes | None, p: Paging) -> tuple[str, bytes]:
    """下一页的请求：(地址, 请求正文)。翻页字段在哪就改哪，其他原样。"""
    request = request or b""
    if p.where == JSON:
        return url, _json_put(request, p)
    if p.where == FORM:
        pairs = urllib.parse.parse_qsl(request.decode("utf-8", "replace"), keep_blank_values=True)
        name = p.path[0] if p.path else p.param
        out = [(k, _put(v, p.next_value) if k == name else v) for k, v in pairs]
        if not any(k == name for k, _ in pairs):
            out.append((name, p.next_value))
        return url, urllib.parse.urlencode(out).encode()
    return next_url(url, p), request


def _json_put(request: bytes, p: Paging) -> bytes:
    """JSON 正文里换掉翻页字段：原来是数字、新值也是数字就写数字，不然写字符串。"""
    data = json.loads(request)
    node = data
    for k in p.path[:-1]:
        node = node[k]
    last = p.path[-1] if p.path else p.param
    old = node.get(last) if isinstance(node, dict) else None
    if isinstance(old, int) and not isinstance(old, bool) and p.next_value.lstrip("-").isdigit():
        node[last] = int(p.next_value)
    elif isinstance(old, str):
        node[last] = _put(old, p.next_value)
    else:
        node[last] = p.next_value
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def next_url(url: str, p: Paging) -> str:
    """把地址里的翻页参数换成下一页的（没有就加上）；其他参数原样。"""
    parts = urllib.parse.urlsplit(url)
    pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    out, done = [], False
    for k, v in pairs:
        if k.lower() == p.param:
            out.append((k, _put(v, p.next_value)))
            done = True
        else:
            out.append((k, v))
    if not done:
        out.append((p.param, p.next_value))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(out)))


def _put(old: str, value: str) -> str:
    """参数值本身是一小段 JSON（{"offset": "…"}）：只换里面那个游标；不是就整个换掉。"""
    try:
        data = json.loads(old)
    except ValueError:
        return value
    if not isinstance(data, dict):
        return value
    key = next((k for k in data if k.lower() in CURSOR_PARAMS or k.lower() in NEXT_KEYS), None)
    if key is None:
        return value
    return json.dumps({**data, key: value}, ensure_ascii=False, separators=(",", ":"))


PAGE_SIZE = 20  # 接着要时每页至少这么多条（第一页常是只给几条的预览）


def bigger_pages(url: str, request: bytes | None, mime: str, p: Paging, size: int = PAGE_SIZE) -> tuple[str, bytes]:
    """把每页条数（limit / ps / count…）调到至少 size：只用于游标、偏移翻页（页码翻页改了条数，后面几页的起点就错了）。
    没有条数字段、或已经够大：原样。"""
    request = request or b""
    if p.kind not in ("cursor", "offset"):
        return url, request
    field = next(((w, k, v, path) for w, k, v, path in fields_of(url, request, mime)
                  if k in SIZE_PARAMS and str(v).isdigit() and 0 < int(v) < size), None)
    if field is None:
        return url, request
    where, key, _, path = field
    bump = Paging(more=True, total=None, got=0, param=key, next_value=str(size), where=where, path=path)
    return next_request(url, request, bump)
