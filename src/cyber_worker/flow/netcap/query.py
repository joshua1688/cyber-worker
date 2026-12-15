"""查抓到的请求用的条件（搜索 + 筛选），「网络」页、助手工具、导出共用。

关键字可以选搜哪里（网址 / 请求头 / 请求正文 / 响应头 / 响应正文），分不分大小写、是不是正则；
再按方法、状态码范围、耗时范围、协议、资源类型（多选）、内容类型（多选）、网站、网站类型、时间筛。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SCOPES = ("url", "req_headers", "req_body", "resp_headers", "resp_body")
PROTOCOLS = ("http", "https", "ws")


@dataclass
class Query:
    text: str = ""
    scopes: set[str] = field(default_factory=lambda: {"url"})
    case: bool = False
    regex: bool = False
    method: str = ""
    kinds: set[str] = field(default_factory=set)       # 资源类型（classify.KINDS），空 = 都要
    contents: set[str] = field(default_factory=set)    # 内容类型（records.CONTENT_KINDS），空 = 都要
    site: str = ""                                      # 网站（可注册域名）：请求发到的、或发起它的网页所在的
    site_kind: str = ""
    status_from: int | None = None
    status_to: int | None = None
    ms_from: int | None = None
    ms_to: int | None = None
    protocol: str = ""
    since: float = 0
    until: float = 0
    errors: bool = False                                # 只要出错的
    client: str = ""                                    # 从哪来的（device = 接着的手机 / 平板，开头对上就算）
    limit: int = 200

    def matcher(self):
        """关键字 → 判断一段字里有没有的函数；没关键字是 None。正则写错了当普通字找。"""
        if not self.text:
            return None
        if self.regex:
            try:
                rx = re.compile(self.text, 0 if self.case else re.I)
                return lambda s: bool(rx.search(s))
            except re.error:
                pass
        if self.case:
            return lambda s: self.text in s
        low = self.text.lower()
        return lambda s: low in s.lower()


def from_dict(d: dict) -> Query:
    """页面、助手传来的条件（JSON）→ Query；不认识的字段不管。"""
    q = Query()
    for k in ("text", "method", "site", "site_kind", "protocol", "client"):
        if isinstance(d.get(k), str):
            setattr(q, k, d[k].strip())
    for k in ("case", "regex", "errors"):
        if k in d:
            setattr(q, k, bool(d[k]))
    for k in ("status_from", "status_to", "ms_from", "ms_to", "limit"):
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            setattr(q, k, int(v))
    for k in ("since", "until"):
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            setattr(q, k, float(v))
    for k in ("scopes", "kinds", "contents"):
        v = d.get(k)
        if isinstance(v, str):
            v = [x for x in v.split(",") if x]
        if isinstance(v, list):
            setattr(q, k, {str(x) for x in v if str(x)})
    q.scopes = {s for s in q.scopes if s in SCOPES} or {"url"}
    q.limit = max(1, min(q.limit, 5000))
    return q
