"""一次请求 + 响应（exchange，HAR 的 entry）、WebSocket 消息，和存储接口。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from cyber_worker.automation.netcap.query import Query

Headers = list[tuple[str, str]]


def header(headers: Headers, name: str, default: str = "") -> str:
    """头里第一个叫这个名字的值（不分大小写）。"""
    low = name.lower()
    return next((v for k, v in headers if k.lower() == low), default)


@dataclass
class WsMessage:
    t: float               # 收到的时间（epoch 秒）
    from_client: bool      # 网页发出去的（True）/ 服务器发来的
    opcode: int            # 1 文字、2 二进制
    size: int              # 解压后的长度
    data: bytes            # 内容（超过上限只留前面）


@dataclass
class Exchange:
    """代理看到的一次请求和它的响应。正文是线上的原样（还没按 Content-Encoding 解压），超过上限只留前面。"""
    id: str
    started: float
    method: str
    url: str
    req_headers: Headers = field(default_factory=list)
    req_body: bytes = b""
    req_size: int = 0
    status: int = 0
    reason: str = ""
    resp_headers: Headers = field(default_factory=list)
    resp_body: bytes = b""
    resp_size: int = 0          # 线上的总长度（没留下来的也算）
    truncated: bool = False     # 正文超过上限，只留了前面
    kept: bool = True           # 正文留没留（视频分片、字体这类只记信息）
    ended: float = 0.0
    error: str = ""
    websocket: bool = False
    client: str = ""            # 从哪来的：空 = 我们自己的网页窗口；device:编号 = 接着的手机 / 平板


@dataclass
class Captured:
    """整理好、要存的一条：正文已解压，分好了类。"""
    exchange: Exchange
    body: bytes | None          # 解压后的响应正文；没留是 None
    host: str
    site: str                   # 可注册域名（bilibili.com）
    site_kind: str              # 网站类型（视频 / 社交 / 购物 …，sites.SITE_KINDS）
    page_site: str              # 发起请求的网页是哪个网站（Referer / Origin），跨站的接口按它归
    kind: str                   # 资源类型（classify.KINDS）
    mime: str
    content: str = ""           # 内容类型（评论 / 动态 / 视频 / 商品 / 用户 …，records.CONTENT_KINDS）；认不出是 ""
    items: list[dict] = field(default_factory=list)  # 从正文里认出来的一条条（records 认出的 dict）
    session: str = ""           # 第几次开着抓（工作室每启动一次是一段）


@dataclass
class Row:
    """存储里查出来的一条（列表用，不带正文）。"""
    id: str
    started: float
    ended: float
    method: str
    url: str
    host: str
    site: str
    site_kind: str
    page_site: str
    status: int
    kind: str
    mime: str
    content: str
    size: int
    kept: bool
    truncated: bool
    error: str
    items: int = 0
    session: str = ""
    page_url: str = ""
    client: str = ""


class ExchangeStore(Protocol):
    def put(self, c: Captured) -> None: ...
    def put_ws(self, exchange_id: str, m: WsMessage) -> None: ...
    def add_items(self, exchange_id: str, items: list[dict]) -> None: ...
    def rows(self, q: Query) -> list[Row]: ...
    def detail(self, exchange_id: str) -> dict | None: ...
    def body(self, exchange_id: str) -> bytes | None: ...
    def request_body(self, exchange_id: str) -> bytes | None: ...
    def ws_messages(self, exchange_id: str, limit: int = 500) -> list[WsMessage]: ...
    def items(self, *, since: float = 0, site: str = "", content: str = "", exchange_id: str = "",
              limit: int = 500) -> list[dict]: ...
    def summary(self, since: float = 0) -> dict: ...
    def sessions(self) -> list[dict]: ...
    def prune(self, before: float) -> int: ...
    def clear(self) -> None: ...
