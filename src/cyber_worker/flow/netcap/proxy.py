"""本机中间人代理（forward proxy + TLS 中间人）：只给我们自己的网页窗口用。

流程：网页发 CONNECT 网站:443 → 回 200 → 用现签的网站证书和网页握手 → 读出明文请求 → 用真证书连真网站转过去
→ 响应原样转回网页，同时复制一份记下来。普通 http 的代理请求（GET http://…）同样转发、记录。
WebSocket（101）以后两边的字节原样对转，旁听帧记消息。

改动只有一处：请求里网页说能收 br / zstd 压缩时，没装解压库就去掉这两种（服务器改回 gzip），不然记下来的正文解不开。
代理自己出错（上游连不上、证书不对）回 502 给网页，记一条带 error 的。

拦截器（Interceptor）：每个请求发出前、响应回来后按优先级过一遍，记录、屏蔽、改写都是拦截器，加功能往链上插，不改这里。
放行（passthrough）：名单里的网站、和网页那边握手失败过的网站，只原样转发加密的字节，不解开（页面照样能用，只是看不到内容）。"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import ssl
import threading
import time
import uuid
from collections.abc import Callable
from typing import cast
from urllib.parse import urlsplit

from cyber_worker.flow.netcap import http1, streams
from cyber_worker.flow.netcap.certs import Authority
from cyber_worker.flow.netcap.classify import kind_of_mime
from cyber_worker.flow.netcap.decode import DECODABLE
from cyber_worker.flow.netcap.model import Exchange, WsMessage, header
from cyber_worker.flow.netcap.upstream import Upstream
from cyber_worker.flow.netcap.wsframes import KEEP, FrameReader, deflate_of

BODY_MAX = 8 * 1024 * 1024   # 一个正文最多留这么多
CONNECT_TIMEOUT = 15.0
IDLE_TIMEOUT = 120.0         # 网页那边一个连接这么久不发新请求就关
WS_MESSAGES_MAX = 5000       # 一条 WebSocket 最多记这么多条消息
_HOP = {"proxy-connection", "proxy-authorization", "proxy-authenticate"}
FIRST_WAIT = 2.0             # 解开以后等对方开口的时间：网页请求马上就来，这么久没来是等服务器先开口的协议
PASSED = "没解开（放行的网站，只记了连过）"
NOT_HTTP = "不是网页请求，原样转发了（只记了连过、传了多少）"
HANDSHAKE_FAILS = 4          # 和网页握手失败这么多次、一次也没成过的网站，以后只放行不解开
# （网页窗口抢先建的连接常被它自己拒一两次，同一个网站后面的连接照样能解开：不能一失败就放行）


class Interceptor:
    """拦截器：`on_request` 返回一个 Exchange（带 status）就不再发给网站、直接拿它回网页（屏蔽、映射本地）；
    `on_response` 在响应转回网页之前看（记录、分析）。priority 小的先过。"""
    priority = 0

    def on_request(self, ex: Exchange) -> Exchange | None:
        return None

    def on_response(self, ex: Exchange) -> None:
        return None


def _accepted(value: str) -> str:
    """Accept-Encoding 只留解得开的。"""
    keep = [p for p in (x.strip() for x in value.split(",")) if p and p.split(";")[0].strip().lower() in DECODABLE]
    return ", ".join(keep) or "identity"


def keep_body(mime: str, url: str, fetched: bool = False) -> bool:
    """正文值不值得留：网页、接口数据、文字留；图片、视频、脚本、字体只记信息。
    fetched：网页用 fetch / XHR 要的、或者是 POST：类型写成 JS 也是数据（贴吧的楼层就是这样回的）。"""
    kind = kind_of_mime(mime)
    if fetched and kind in ("script", "style"):
        kind = "api"
    return kind in ("document", "api", "") and not url.lower().split("?")[0].endswith((".m4s", ".ts", ".mp4"))


class CaptureProxy:
    """代理服务：自己的事件循环跑在一个线程里。每记完一条调 on_exchange，WebSocket 每条消息调 on_ws。"""

    def __init__(self, ca: Authority, on_exchange: Callable[[Exchange], None],
                 on_ws: Callable[[str, WsMessage], None] | None = None, *, body_max: int = BODY_MAX,
                 upstream_ssl: ssl.SSLContext | None = None, host: str = "127.0.0.1",
                 interceptors: list[Interceptor] | None = None, passthrough: set[str] | None = None,
                 client: str = "", fail_limit: int = HANDSHAKE_FAILS):
        self.ca = ca
        self.interceptors = sorted(interceptors or [], key=lambda i: i.priority)
        self.passthrough = {h.lower() for h in passthrough or ()}  # 只放行不解开的网站（后缀匹配）
        self._failed: dict[str, int] = {}
        self._shook: set[str] = set()  # 握手成过的网站：再失败也不放行
        self.client = client          # 记下来的每一条标上从哪来的
        # 握手失败几次就只放行：手机上不信这张证书的应用一失败就放行（不然那个应用一直连不上网），
        # 同一个网站别的应用解开过也一样放行
        self.fail_limit = fail_limit
        def tagged(ex: Exchange) -> None:
            ex.client = ex.client or self.client
            on_exchange(ex)
        self.on_exchange = tagged
        self.on_ws = on_ws or (lambda _id, _m: None)
        self.body_max = body_max
        self.host = host
        self.port = 0
        self.upstream = Upstream(base=upstream_ssl)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: asyncio.AbstractServer | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None

    # ---------- 起停 ----------
    def start(self, port: int = 0) -> int:
        """起服务，返回端口。`port` 被占了就换一个。"""
        self._thread = threading.Thread(target=self._run, args=(port,), name="netcap-proxy", daemon=True)
        self._thread.start()
        self._ready.wait(10)
        if self._error is not None:
            raise self._error
        return self.port

    def _run(self, port: int) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            try:
                self._server = loop.run_until_complete(asyncio.start_server(
                    self._client, self.host, port, limit=http1.HEAD_MAX))
            except OSError:
                if not port:
                    raise
                self._server = loop.run_until_complete(asyncio.start_server(
                    self._client, self.host, 0, limit=http1.HEAD_MAX))
            self.port = self._server.sockets[0].getsockname()[1]
        except BaseException as e:  # noqa: BLE001 - 交回 start() 抛
            self._error = e
            self._ready.set()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            loop.close()

    def stop(self) -> None:
        loop, server = self._loop, self._server
        if loop is None or server is None:
            return

        async def _down():
            server.close()
            for task in [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]:
                task.cancel()
            loop.stop()

        with contextlib.suppress(RuntimeError):
            asyncio.run_coroutine_threadsafe(_down(), loop)
        if self._thread is not None:
            self._thread.join(5)
        self._loop = self._server = None

    # ---------- 一个网页连接 ----------
    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        pool: dict[tuple[str, int, bool], tuple[asyncio.StreamReader, asyncio.StreamWriter]] = {}
        try:
            head = await asyncio.wait_for(http1.read_head(reader), IDLE_TIMEOUT)
            if head is None:
                return
            method = head.parts[0].upper()
            if method == "CONNECT":
                host, port = _authority(head.parts[1] if len(head.parts) > 1 else "")
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                tls = port != 80
                if tls and self._passed(host):
                    await self._tunnel(reader, writer, host, port)
                    return
                if tls:
                    try:
                        await writer.start_tls(self.ca.context_for(host))
                        self._shook.add(host.lower())
                    except (ssl.SSLError, OSError) as e:
                        self._failed[host.lower()] = self._failed.get(host.lower(), 0) + 1
                        self._done(Exchange(id=uuid.uuid4().hex[:16], started=time.time(), ended=time.time(),
                                            method="CONNECT", url=f"https://{host}:{port}", kept=False,
                                            error=f"网页没接受本机证书，握手失败：{e!r}"[:300]))  # 记下来，不然看不出为什么没解开
                        raise
                first, is_http = await http1.sniff_method(reader, FIRST_WAIT)
                if not is_http:  # 解开以后不是网页请求（MQTT 之类，或等服务器先开口的协议）：原样转发，不掐断
                    await self._tunnel(reader, writer, host, port, first=first, tls=tls, note=NOT_HTTP)
                    return
                head = await http1.read_head(reader, first)
                if head is None:
                    return
                await self._serve(reader, writer, pool, "https" if tls else "http", host, port, head)
            else:
                await self._serve(reader, writer, pool, "http", "", 80, head)
        except (TimeoutError, OSError, ssl.SSLError, asyncio.IncompleteReadError, http1.BadMessage,
                asyncio.LimitOverrunError, ValueError):
            pass
        finally:
            for _r, w in pool.values():
                w.close()
            writer.close()

    def _passed(self, host: str) -> bool:
        h = host.lower()
        fails = self._failed.get(h, 0)
        failing = fails >= self.fail_limit and (h not in self._shook or self.fail_limit < HANDSHAKE_FAILS)
        return failing or any(h == p or h.endswith("." + p) for p in self.passthrough)

    async def _tunnel(self, reader, writer, host: str, port: int, *, first: bytes = b"", tls: bool = False,
                      note: str = PASSED) -> None:
        """两边的字节原样对转，只记一条「连过这个网站」。没解开的（放行）直接转加密的字节；
        解开了却不是网页请求的（tls）：和网站另起一条加密连接，把已经读走的开头（first）先补上再对转。"""
        ex = Exchange(id=uuid.uuid4().hex[:16], started=time.time(), method="CONNECT",
                      url=f"{'https' if tls or note == PASSED else 'http'}://{host}:{port}", kept=False)
        try:
            ur, uw = await self.upstream.open(host, port, tls=tls, timeout=CONNECT_TIMEOUT, alpn=False)
        except (TimeoutError, OSError, ssl.SSLError) as e:
            ex.error, ex.ended = f"连不上网站：{e}", time.time()
            self.on_exchange(ex)
            return
        sizes = [len(first), 0]
        if first:
            uw.write(first)

        async def pipe(src, dst, i: int) -> None:
            try:
                while data := await src.read(http1.CHUNK):
                    sizes[i] += len(data)
                    dst.write(data)
                    await dst.drain()
            except (OSError, asyncio.IncompleteReadError):
                pass
            finally:
                with contextlib.suppress(OSError):
                    dst.close()

        await asyncio.gather(pipe(reader, uw, 0), pipe(ur, writer, 1))
        ex.req_size, ex.resp_size, ex.ended, ex.status = sizes[0], sizes[1], time.time(), 200
        ex.error = note
        self.on_exchange(ex)

    async def _serve(self, reader, writer, pool, scheme: str, host: str, port: int, first: http1.Head | None) -> None:
        """一个连接上的请求一个接一个处理（浏览器不用流水线），直到有一方要关。"""
        head = first
        while True:
            if head is None:
                head = await asyncio.wait_for(http1.read_head(reader), IDLE_TIMEOUT)
                if head is None:
                    return
            go_on = await self._one(reader, writer, pool, scheme, host, port, head)
            if not go_on:
                return
            head = None

    async def _one(self, reader, writer, pool, scheme: str, host: str, port: int, head: http1.Head) -> bool:
        parts = head.parts
        if len(parts) < 3:
            raise http1.BadMessage("请求行不对")
        method, target, version = parts[0], parts[1], parts[2]
        if target.startswith(("http://", "https://")):  # 普通代理请求：绝对地址
            u = urlsplit(target)
            scheme, host = u.scheme, u.hostname or ""
            port = u.port or (443 if scheme == "https" else 80)
            target = (u.path or "/") + (f"?{u.query}" if u.query else "")
        url = f"{scheme}://{_host_port(host, port, scheme)}{target}"
        headers = [(k, v) for k, v in head.headers if k.lower() not in _HOP]
        headers = [(k, _accepted(v)) if k.lower() == "accept-encoding" else (k, v) for k, v in headers]
        ex = Exchange(id=uuid.uuid4().hex[:16], started=time.time(), method=method, url=url, req_headers=headers)
        websocket = "websocket" in header(headers, "upgrade").lower()
        for i in self.interceptors:
            made = i.on_request(ex)
            if made is not None:  # 拦截器直接回了（屏蔽、映射本地）：请求正文读掉，不发给网站
                await http1.relay_body(reader, cast(asyncio.StreamWriter, _Sink()), headers, http1.Tee(0))
                await self._answer(writer, made)
                return not http1.wants_close(version, headers)
        key = (host, port, scheme == "https")
        up = pool.get(key)
        fresh = up is None or up[0].at_eof()
        if fresh:
            try:
                up = await self.upstream.open(host, port, tls=scheme == "https", timeout=CONNECT_TIMEOUT,
                                              limit=http1.HEAD_MAX)
            except (TimeoutError, OSError, ssl.SSLError) as e:
                await self._fail(writer, ex, f"连不上网站：{e}")
                return False
            pool[key] = up
        assert up is not None
        ur, uw = up
        uw.write(http1.build_head(f"{method} {target} {version}", headers))
        req = http1.Tee(self.body_max)
        await http1.relay_body(reader, uw, headers, req)
        await uw.drain()
        ex.req_body, ex.req_size = req.data, req.size
        resp = await asyncio.wait_for(http1.read_head(ur), IDLE_TIMEOUT * 2)
        if resp is None:  # 复用的连接被服务器关了：这次的请求也没送到
            pool.pop(key, None)
            await self._fail(writer, ex, "网站没有回应就断开了")
            return False
        while resp is not None and _status(resp) in (100, 102, 103):  # 中间状态：转过去接着读
            writer.write(resp.raw)
            resp = await http1.read_head(ur)
        if resp is None:
            await self._fail(writer, ex, "网站没有回应就断开了")
            return False
        ex.status = _status(resp)
        ex.reason = resp.parts[2] if len(resp.parts) > 2 else ""
        ex.resp_headers = resp.headers
        writer.write(resp.raw)
        await writer.drain()
        if ex.status == 101 and websocket:
            ex.websocket = True
            ex.ended = time.time()
            self._done(ex)
            pool.pop(key, None)
            await self._websocket(reader, writer, ur, uw, ex)
            return False
        mime = header(resp.headers, "content-type").split(";")[0].strip()
        fetched = method.upper() == "POST" or header(headers, "sec-fetch-dest").lower() == "empty"
        ex.kept = keep_body(mime, url, fetched)
        no_body = method.upper() == "HEAD" or ex.status in (204, 304) or 100 <= ex.status < 200
        mode = streams.mode_of(mime) if not no_body else ""
        body = http1.Tee(self.body_max if ex.kept else 0)
        if mode:  # 流式返回：先记一条（页面、助手马上看得到），每收到一个事件记一条消息
            self.on_exchange(dataclasses.replace(ex, ended=time.time()))
            body = _StreamTee(self.body_max, streams.EventSplitter(mode, header(resp.headers, "content-encoding")),
                              lambda data: self._event(ex.id, data))
        until_close = not http1.is_chunked(resp.headers) and http1.length_of(resp.headers) is None
        if not no_body:
            try:
                await http1.relay_body(ur, writer, resp.headers, body, until_close=until_close)
                await writer.drain()
            finally:
                if isinstance(body, _StreamTee):
                    body.close()
        ex.resp_body, ex.resp_size, ex.truncated = body.data, body.size, body.truncated
        ex.ended = time.time()
        self._done(ex)
        closing = (http1.wants_close(version, headers) or http1.wants_close(resp.parts[0], resp.headers)
                   or (until_close and not no_body))
        if closing:
            pool.pop(key, None)
            uw.close()
        return not (closing and (until_close or http1.wants_close(version, headers)))

    def _event(self, exchange_id: str, data: bytes) -> None:
        self.on_ws(exchange_id, WsMessage(time.time(), False, 1, len(data), data[:KEEP]))

    def _done(self, ex: Exchange) -> None:
        for i in self.interceptors:
            with contextlib.suppress(Exception):
                i.on_response(ex)
        self.on_exchange(ex)

    async def _answer(self, writer: asyncio.StreamWriter, ex: Exchange) -> None:
        body = ex.resp_body
        heads = [(k, v) for k, v in ex.resp_headers if k.lower() not in ("content-length", "transfer-encoding")]
        writer.write(http1.build_head(f"HTTP/1.1 {ex.status} {ex.reason or 'OK'}",
                                      [*heads, ("Content-Length", str(len(body)))]) + body)
        await writer.drain()
        ex.resp_size, ex.ended = len(body), time.time()
        self.on_exchange(ex)

    async def _fail(self, writer: asyncio.StreamWriter, ex: Exchange, why: str) -> None:
        ex.status, ex.error, ex.ended = 502, why, time.time()
        self.on_exchange(ex)
        body = why.encode("utf-8")
        with contextlib.suppress(OSError):
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Type: text/plain; charset=utf-8\r\n"
                         + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
            await writer.drain()

    async def _websocket(self, cr, cw, ur, uw, ex: Exchange) -> None:
        deflate, client_fresh, server_fresh = deflate_of(header(ex.resp_headers, "sec-websocket-extensions"))
        count = [0]

        async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter, frames: FrameReader) -> None:
            try:
                while data := await src.read(http1.CHUNK):
                    dst.write(data)
                    await dst.drain()
                    for m in frames.feed(data):
                        if count[0] < WS_MESSAGES_MAX:
                            count[0] += 1
                            self.on_ws(ex.id, m)
            except (OSError, ssl.SSLError, asyncio.IncompleteReadError):
                pass
            finally:
                with contextlib.suppress(OSError):
                    dst.close()

        await asyncio.gather(pipe(cr, uw, FrameReader(True, deflate, client_fresh)),
                             pipe(ur, cw, FrameReader(False, deflate, server_fresh)))


class _StreamTee(http1.Tee):
    """流式返回：照常复制正文，同时拆出一个个事件交出去（一个连接最多 WS_MESSAGES_MAX 条）。"""

    def __init__(self, cap: int, splitter: streams.EventSplitter, emit: Callable[[bytes], None]):
        super().__init__(cap)
        self.splitter, self.emit, self.count = splitter, emit, 0

    def add(self, data: bytes) -> None:
        super().add(data)
        self._out(self.splitter.feed(data))

    def close(self) -> None:
        self._out(self.splitter.close())

    def _out(self, events: list[bytes]) -> None:
        for e in events:
            if self.count < WS_MESSAGES_MAX:
                self.count += 1
                with contextlib.suppress(Exception):
                    self.emit(e)


class _Sink:
    """读掉不要的正文时用的假写端。"""

    def write(self, data: bytes) -> None:
        pass

    async def drain(self) -> None:
        pass


def _status(head: http1.Head) -> int:
    try:
        return int(head.parts[1])
    except (IndexError, ValueError) as e:
        raise http1.BadMessage("状态行不对") from e


def _authority(text: str) -> tuple[str, int]:
    if text.startswith("["):  # [IPv6]:port
        host, _, rest = text[1:].partition("]")
        return host, int(rest.lstrip(":") or 443)
    host, _, port = text.rpartition(":")
    if not host:
        return port, 443
    return host, int(port or 443)


def _host_port(host: str, port: int, scheme: str) -> str:
    h = f"[{host}]" if ":" in host else host
    default = 443 if scheme == "https" else 80
    return h if port == default else f"{h}:{port}"
