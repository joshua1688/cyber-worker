"""抓包服务：起代理、把代理的地址和根证书写给我们的网页窗口（proxy.json）、在后台把每条整理好（解压、分类、认内容）存起来。

网页窗口（studio/cover 的助手浏览器、后台网页）启动时读 user_data/netcap/proxy.json：端口连得上就走代理并只额外信这张根证书；
文件不在或端口连不上就直连（工作室没开时网页照常能用）。"""

from __future__ import annotations

import contextlib
import json
import queue
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from cyber_worker.automation.netcap import (
    block,
    login,
    msgpack_frames,
    paging,
    protobuf,
    records,
    replay,
    resend,
    shapes,
    sites,
    wrappers,
)
from cyber_worker.automation.netcap.certs import Authority
from cyber_worker.automation.netcap.classify import kind_of
from cyber_worker.automation.netcap.decode import decode
from cyber_worker.automation.netcap.model import Captured, Exchange, ExchangeStore, Headers, Row, WsMessage, header
from cyber_worker.automation.netcap.proxy import BODY_MAX, CaptureProxy, Interceptor
from cyber_worker.automation.netcap.query import Query
from cyber_worker.automation.netcap.saved_requests import SavedRequests
from cyber_worker.automation.netcap.stream_items import StreamItems

PROXY_FILE = "proxy.json"
LATER_MAX = 60  # 找最近的登录凭证时，同一个网站最多往回看这么多条
DAY = 86400
QUEUE_MAX = 5000   # 后台来不及存时最多排这么多条，再多就丢（不拖慢网页）
PAUSE = 0.8             # 连着要下一页之间歇一下（像人翻页，也不招网站限流）


@dataclass
class Resent:
    """重放一条的结果：sent 是发出去的那次（只存不发、没发成是 None），why 是没发的原因。"""
    sent: Captured | None = None
    why: str = ""
    renewed: list[str] = field(default_factory=list)  # 换成最近的凭证头
    saved: str = ""                                   # 存成的名字


class CaptureService:
    def __init__(self, folder: Path, store: ExchangeStore, *, keep_days: int = 3, body_max: int = BODY_MAX,
                 passthrough: set[str] | None = None, on_new: Callable[[Row], None] | None = None,
                 interceptors: list[Interceptor] | None = None):
        self.folder = folder
        self.store = store
        self.keep_days = keep_days
        self.body_max = body_max
        self.passthrough = passthrough or set()
        self.on_new = on_new                  # 存好一条（页面实时刷新用）
        self.interceptors = interceptors or []
        # 带签名的接口要后面几页：在后台网页里打开网页滚到底（page_more.scroll_page）；没设就只能说改用画面
        self.page_scroller: Callable[..., str] | None = None
        self.session = time.strftime("%Y%m%d-%H%M%S")
        self.proxy: CaptureProxy | None = None
        self.ca: Authority | None = None
        self.error = ""
        self._queue: queue.Queue = queue.Queue(QUEUE_MAX)
        self._writer: threading.Thread | None = None
        self.dropped = 0
        self.streams = StreamItems()  # WebSocket 消息、流式返回的事件边收边认（只在记录线程里用）
        self.wrappers = wrappers.WrapperBook(folder / "wrappers.json")  # 各接口记住的认法
        self.saved = SavedRequests(folder / "saved_requests.json")  # 起了名字存下来的请求
        self.device_proxy: CaptureProxy | None = None  # 接着的手机 / 平板走的那一路（要时才起）

    @property
    def running(self) -> bool:
        return self.proxy is not None

    @property
    def port(self) -> int:
        return self.proxy.port if self.proxy else 0

    @property
    def ca_path(self) -> Path:
        return self.folder / "ca" / "ca.pem"

    # ---------- 起停 ----------
    def start(self) -> bool:
        if self.proxy is not None:
            return True
        try:
            self.ca = Authority(self.folder / "ca")
            proxy = CaptureProxy(self.ca, self._got, self._got_ws, body_max=self.body_max,
                                 interceptors=self.interceptors, passthrough=self.passthrough)
            port = proxy.start(self._last_port())  # 尽量用上次的端口：工作室重启时还开着的浏览器接着能用
        except Exception as e:  # noqa: BLE001 - 起不来不影响别的：网页直连
            self.error = f"抓包没起来：{e}"
            return False
        self.proxy = proxy
        self._writer = threading.Thread(target=self._write_loop, name="netcap-writer", daemon=True)
        self._writer.start()
        (self.folder / PROXY_FILE).write_text(json.dumps({"port": port, "ca": str(self.ca_path.resolve())}), encoding="utf-8")
        with contextlib.suppress(Exception):
            self.store.prune(time.time() - self.keep_days * DAY)
        return True

    def _last_port(self) -> int:
        try:
            port = int(json.loads((self.folder / PROXY_FILE).read_text(encoding="utf-8"))["port"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0
        with socket.socket() as s:  # 还被占着（上一个工作室没退干净）就换一个
            return 0 if s.connect_ex(("127.0.0.1", port)) == 0 else port

    def device_port(self) -> int:
        """手机 / 平板的流量走的端口（单独一路：记录标上 device，握手失败一次就只放行）。抓包没开是 0。"""
        if self.proxy is None or self.ca is None:
            return 0
        if self.device_proxy is None:
            proxy = CaptureProxy(self.ca, self._got, self._got_ws, body_max=self.body_max, interceptors=self.interceptors,
                                 passthrough=self.passthrough, client="device", fail_limit=1)
            try:
                proxy.start()
            except Exception as e:  # noqa: BLE001 - 起不来：手机不走代理
                self.error = f"手机那一路抓包没起来：{e}"
                return 0
            self.device_proxy = proxy
        return self.device_proxy.port

    def close(self) -> None:
        if self.device_proxy is not None:
            self.device_proxy.stop()
            self.device_proxy = None
        proxy, self.proxy = self.proxy, None
        if proxy is not None:
            proxy.stop()
        self._queue.put(None)
        if self._writer is not None:
            self._writer.join(5)
        (self.folder / PROXY_FILE).unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            self.wrappers.save()

    # ---------- 记下来 ----------
    def _got(self, ex: Exchange) -> None:
        if ex.reason == block.BLOCKED:  # 拦下的广告 / 统计：不存，拦截器自己计数
            return
        try:
            self._queue.put_nowait(("http", ex))
        except queue.Full:
            self.dropped += 1

    def _got_ws(self, exchange_id: str, m: WsMessage) -> None:
        try:
            self._queue.put_nowait(("ws", (exchange_id, m)))
        except queue.Full:
            self.dropped += 1

    def _write_loop(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            kind, data = job
            try:
                if kind == "ws":
                    self.store.put_ws(*data)
                    self.store.add_items(data[0], self.streams.feed(*data))
                    continue
                c = self.captured(data)
                self.store.put(c)
                if self.on_new is not None:
                    self.on_new(self._row_of(c))
            except Exception:  # noqa: BLE001,S112 - 一条存不了不影响后面的
                continue

    def captured(self, ex: Exchange) -> Captured:
        """解压、分类、认内容。"""
        host = sites.host_of(ex.url)
        site = sites.site_of(host)
        page = header(ex.req_headers, "referer") or header(ex.req_headers, "origin")
        kind = kind_of(ex.url, ex.req_headers, ex.resp_headers, ex.websocket)
        # 网页本身属于它自己的网站（Referer 是从哪跳过来的）；接口、图片属于发起它的网页
        page_site = site if kind == "document" or not page else sites.site_of(sites.host_of(page))
        mime = header(ex.resp_headers, "content-type").split(";")[0].strip().lower()
        body = None
        if ex.kept and ex.resp_body:
            body = decode(ex.resp_body, header(ex.resp_headers, "content-encoding"))
        content: str = ""
        items: list[dict] = []
        if body and b"ecurity" in body and mime.endswith("json"):  # 登录回复里给长连接的钥匙：记下，后面的加密推送才解得开
            with contextlib.suppress(ValueError):
                self.streams.klink.learn(json.loads(body))
        if body and kind in ("api", "document", "other"):
            content, items = records.items_of(body, datetime.now(), page=kind == "document", url=ex.url)
            if kind != "document":  # 接口：通用办法认出的学进记住的认法，再照记住的补（用户改过的字段以用户为准）
                self.wrappers.learn(ex.url, items)
                items = self.wrappers.refine(ex.url, body, items)
                if items and not content:
                    kinds = [i.get("kind", "") for i in items]
                    content = max(set(kinds), key=kinds.count)
            if not items and kind != "document" and _binary(body, mime):  # MessagePack 有字段名；protobuf / gRPC 没有，按形状认
                packed = msgpack_frames.parse(body)
                items = [it for o in packed for it in records.items_in(o)] if packed else []
                items = items or shapes.items_in(packed or protobuf.parse(body))
                kinds = [i["kind"] for i in items]
                content = max(set(kinds), key=kinds.count) if kinds else ""
        return Captured(exchange=ex, body=body, host=host, site=site,
                        site_kind=sites.kind_of_site(sites.host_of(page) if page_site and page_site != site else host),
                        page_site=page_site, kind=kind, mime=mime, content=content,
                        items=[records.public(i) for i in items], session=self.session)

    @staticmethod
    def _row_of(c: Captured) -> Row:
        ex = c.exchange
        return Row(id=ex.id, started=ex.started, ended=ex.ended, method=ex.method, url=ex.url, host=c.host, site=c.site,
                   site_kind=c.site_kind, page_site=c.page_site, status=ex.status, kind=c.kind, mime=c.mime,
                   content=c.content, size=ex.resp_size, kept=c.body is not None, truncated=ex.truncated,
                   error=ex.error, items=len(c.items), session=c.session, client=ex.client)

    # ---------- 查 ----------
    def rows(self, q: Query) -> list[Row]:
        return self.store.rows(q)

    def page_items(self, site: str, since: float, content: str = "") -> list[dict]:
        """这个网站（或从它的网页发出的）从 since 起接口里认出的一条条：读评论时拿来补全。"""
        return self.store.items(since=since, site=site, content=content, limit=5000)

    def refusals(self, site: str, since: float, limit: int = 400) -> list[login.Refusal]:
        """这个网站（或从它的网页发出的）从 since 起被拒绝、说要登录的接口（读完一页后看有没有内容被挡）。"""
        out: list[login.Refusal] = []
        for r in self.store.rows(Query(site=site, since=since, kinds={"api", "other"}, limit=limit)):
            if r.method.upper() != "GET" and self._writes(r.id):
                continue  # 改东西的请求（点赞、上报积分）要登录不等于内容被挡
            if r.status in (401, 407) or (r.kept and r.size <= login.BODY_MAX):
                body = self.store.body(r.id) if r.kept else None
                if (got := login.refusal(r.url, r.status, body)) is not None:
                    out.append(got)
        return out

    def request_of(self, exchange_id: str) -> bytes:
        """请求正文，压缩过的解开（有的网站把 POST 正文 gzip 了再发）。解不开照原样给。"""
        body = self.store.request_body(exchange_id) or b""
        d = self.store.detail(exchange_id) if body else None
        encoding = header(d["req_headers"], "content-encoding") if d else ""
        return (decode(body, encoding) or body) if encoding else body

    def _writes(self, exchange_id: str) -> bool:
        d = self.store.detail(exchange_id)
        if d is None:
            return False
        body = self.request_of(exchange_id)
        return bool(replay.refused(d["method"], d["url"], body, header(d["req_headers"], "content-type")))

    def since(self, t0: float, site: str = "") -> list[Row]:
        """t0 以后新来的请求（点了一下引出来的）：老的在前。"""
        rows = self.store.rows(Query(site=site, since=t0, limit=2000))
        return sorted(rows, key=lambda r: r.started)

    def paging_of(self, row: Row) -> paging.Paging | None:
        if not row.kept:
            return None
        request, mime, signed = b"", "", False
        if row.method.upper() != "GET" and (d := self.store.detail(row.id)) is not None:
            request, mime = self.request_of(row.id), header(d["req_headers"], "content-type")
            signed = replay.signed_by_headers(d["req_headers"])
        p = paging.of(row.url, self.store.body(row.id), row.items, request, mime)
        if p is not None and signed:
            p.signed = True
        return p

    def resend(self, which: str, change: resend.Edit, *, send: bool = True, save_as: str = "") -> Resent:
        """用户点名要重放的一条（which = 抓包编号，或存过的名字）：换上最近的登录凭证、照要求改，发一次，结果存进记录。
        save_as 给名字就存下来（抓包记录会过期，定时重放靠它）；send=False 只存不发。"""
        kept = self.saved.get(which)
        d = kept[0] if kept else self.store.detail(which)
        if d is None:
            return Resent(why="没有这条请求：编号不对，或者抓包记录已经过期清掉了")
        body = kept[1] if kept else self.request_of(which)
        packed = header(d["req_headers"], "content-encoding")
        if not kept and not packed and len(body) < (d.get("req_size") or 0) and change.body is None:
            return Resent(why="这条请求的正文太大没存全，发出去是坏的；要发就把完整的 body 写上")
        if d.get("ws_messages") or header(d["req_headers"], "upgrade").lower() == "websocket":
            return Resent(why="这是一条长连接（WebSocket），不是一次请求，没法单独重放")
        draft, renewed = resend.refresh(resend.Draft(d["method"], d["url"], d["req_headers"], body),
                                        self._later_headers(d))
        draft, missing = resend.edit(draft, change)
        if missing:
            return Resent(why=f"请求里没有这些字段：{'、'.join(missing)}（字段名照 net_get 写 part: request 看到的写）")
        if not draft.url.startswith(("http://", "https://")):
            return Resent(why="网址要以 http:// 或 https:// 开头")
        sent = None
        if send:
            ex = replay.send(draft.method, draft.url, draft.headers, draft.body)
            ex.client = d.get("client") or ""
            sent = self.captured(ex)
            self.store.put(sent)
        name = save_as or (which if kept and renewed else "")  # 存过的：凭证换了新的就跟着更新
        if name:
            if kept and not save_as:  # 这次临时改的字段不留下，只更新凭证
                draft, _ = resend.refresh(resend.Draft(d["method"], d["url"], d["req_headers"], body), self._later_headers(d))
            host = sites.host_of(draft.url)
            self.saved.put(name, {"method": draft.method, "url": draft.url, "req_headers": draft.headers, "host": host,
                                  "site": sites.site_of(host), "client": d.get("client")}, draft.body, time.time())
        return Resent(sent=sent, renewed=renewed, saved=save_as)

    def _later_headers(self, d: dict) -> list[Headers]:
        """同一个域名、同一个来源（我们的网页 / 同一台设备）比它晚的请求头，新的在前。"""
        rows = self.store.rows(Query(site=d["site"], since=d["started"], limit=LATER_MAX))
        rows = sorted((r for r in rows if r.id != d["id"] and r.host == d["host"] and r.client == (d.get("client") or "")
                       and r.status not in (401, 403)), key=lambda r: r.started, reverse=True)
        got = (self.store.detail(r.id) for r in rows)
        return [x["req_headers"] for x in got if x is not None]

    def fetch_more(self, exchange_id: str, pages: int, limit: int, pause: float = PAUSE,
                   stop: Callable[[], bool] = lambda: False,
                   enough: Callable[[list[dict]], bool] | None = None) -> tuple[list[dict], int, str]:
        """照这条请求接着要后面几页（只读数据的请求、同一个网站同一个接口）：(新认出的条, 要了几页, 停下的原因)。
        enough(到目前要来的条) 为真就不再往后要（比如已经翻到比要的时间早的了）。
        GET 改地址里的翻页参数；查询用的 POST 改请求正文里的（JSON / 表单），会改东西的请求不重放。"""
        d = self.store.detail(exchange_id)
        if d is None:
            return [], 0, "没有这条请求"
        method, headers = d["method"].upper(), d["req_headers"]
        request = self.request_of(exchange_id) if method != "GET" else b""
        mime = header(headers, "content-type")
        if method != "GET" and len(request) < (d.get("req_size") or 0):
            return [], 0, "这条请求的正文没存全，不重放，改用画面上点「下一页 / 加载更多」"
        if why := replay.refused(method, d["url"], request, mime):
            return [], 0, f"{why}，不重放"
        p = self.paging_of(self._row_from(d))
        if p is None or not p.param:
            return [], 0, "看不出这个接口怎么翻页"
        if not p.more:
            return [], 0, "接口说已经到头了"
        signed = p.signed or replay.signed_by_headers(headers)
        url, wide = paging.bigger_pages(d["url"], request, mime, p)  # 第一页常是几条的预览：后面每页要多一点
        got, done, why, first_refused = self._fetch_direct({**d, "url": url}, wide, mime, p, signed, pages, limit,
                                                           pause, stop, enough)
        if first_refused and (url, wide) != (d["url"], request):  # 网站不认改过的条数：照原样再试
            got, done, why, first_refused = self._fetch_direct(d, request, mime, p, signed, pages, limit, pause, stop,
                                                               enough)
        if signed and first_refused and self.page_scroller is not None:
            # 带签名、改了参数网站就不认：让网页自己要（很多网站带签名参数却不校验，所以先直接试一页）
            return self._fetch_by_page(d, pages, limit, stop)
        return got, done, why

    def _fetch_direct(self, d: dict, request: bytes, mime: str, p: paging.Paging, signed: bool, pages: int,
                      limit: int, pause: float, stop: Callable[[], bool],
                      enough: Callable[[list[dict]], bool] | None = None) -> tuple[list[dict], int, str, bool]:
        """改翻页字段直接重发：(新认出的条, 要了几页, 停下的原因, 第一页就被拒)。"""
        method, headers, url = d["method"].upper(), d["req_headers"], d["url"]
        got: list[dict] = []
        done = 0
        host, api = sites.site_of(sites.host_of(url)), url.split("?", 1)[0]
        cur: paging.Paging | None = p
        while done < pages and len(got) < limit and cur is not None and cur.more and cur.param:
            if stop():
                return got, done, "停下了", False
            url, request = paging.next_request(url, request, cur)
            if sites.site_of(sites.host_of(url)) != host or url.split("?", 1)[0] != api:
                return got, done, "下一页不在这个接口", False
            ex = replay.send(method, url, headers, request)
            c = self.captured(ex)
            self.store.put(c)
            done += 1
            if ex.error or ex.status >= 400:
                why = ex.error or f"网站回 {ex.status}"
                return got, done, f"{why}（{'请求带签名，' if signed else ''}改用画面上点「下一页 / 加载更多」）", done == 1
            if not c.items:
                said = login.said_of(c.body)
                sign = "请求带签名，改了翻页参数网站不认，" if signed else ""
                return got, done, (f"网站回「{said}」，" if said else "这一页没认出内容，") + \
                    f"{sign}改用 click_capture 点画面上的「下一页 / 加载更多」，或 read_all 滚着读", done == 1
            got += c.items
            cur = paging.of(url, c.body, len(c.items), request, mime)
            if enough is not None and enough(got):
                return got[:limit], done, "够了", False
            time.sleep(pause)
        why = ("够了" if len(got) >= limit else "已经到头" if cur is None or not cur.more else f"要了 {done} 页")
        return got[:limit], done, why, False

    def _fetch_by_page(self, d: dict, pages: int, limit: int, stop: Callable[[], bool]) -> tuple[list[dict], int, str]:
        """地址带签名：不改参数重放，而是在后台网页里打开它所在的网页一直往下滚，让网页自己要；从记录里取同一个接口的新条。"""
        page = header(d["req_headers"], "Referer")
        if not page.startswith(("http://", "https://")):
            return [], 0, "地址带签名，又看不出是哪个网页发的，改用 read_all 滚着读"
        api = d["url"].split("?", 1)[0]
        t0 = time.time()
        seen = {(i.get("who"), i.get("text")) for i in self.store.items(exchange_id=d["id"], limit=5000)}

        def fresh() -> tuple[list[dict], int]:
            self.flush(0.5)
            rows = [r for r in self.since(t0) if r.url.split("?", 1)[0] == api and r.items]
            got = [i for r in rows for i in self.store.items(exchange_id=r.id, limit=5000)
                   if (i.get("who"), i.get("text")) not in seen]
            return got, len(rows)

        assert self.page_scroller is not None
        why = self.page_scroller(page, pages, lambda: len(fresh()[0]) >= limit, stop)
        got, done = fresh()
        if not got:
            return [], done, f"后台网页滚了也没要到新的（{why or '没有后台网页'}），改用 read_all 滚着读"
        return got[:limit], done, f"在后台网页里让网页自己要的（{why}）"

    @staticmethod
    def _row_from(d: dict) -> Row:
        return Row(id=d["id"], started=d["started"], ended=d.get("ended") or 0, method=d["method"], url=d["url"],
                   host=d.get("host", ""), site=d.get("site", ""), site_kind=d.get("site_kind", ""),
                   page_site=d.get("page_site", ""), status=d.get("status", 0), kind=d.get("kind", ""),
                   mime=d.get("mime", ""), content=d.get("content", ""), size=d.get("size", 0), kept=d["kept"],
                   truncated=d["truncated"], error=d.get("error", ""), items=d.get("items", 0),
                   session=d.get("session", ""))

    def flush(self, wait: float = 2.0) -> None:
        """等后台把排着的都存完（读评论前调：刚滚出来的请求也要算上）。"""
        end = time.monotonic() + wait
        while not self._queue.empty() and time.monotonic() < end:
            time.sleep(0.05)




def _binary(body: bytes, mime: str) -> bool:
    """可能是二进制编码的数据（protobuf、gRPC）：类型这么说，或者正文不是文字。"""
    if any(k in mime for k in ("protobuf", "grpc", "octet-stream", "x-protobuf", "proto", "msgpack")):
        return True
    try:
        body[:4096].decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False
