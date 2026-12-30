"""抓包代理的边角情况：复用的连接被关、传到一半断、没加密的非标准端口、先问再发正文、br 压缩。"""

from __future__ import annotations

import gzip
import json
import socket
import ssl
import threading
import time
from collections.abc import Callable

import brotli
import pytest

from cyber_worker.automation.netcap.certs import Authority
from cyber_worker.automation.netcap.decode import decode
from cyber_worker.automation.netcap.model import Exchange
from cyber_worker.automation.netcap.proxy import CaptureProxy
from cyber_worker.automation.netcap.streams import EventSplitter

OK = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"


def _head(c: socket.socket) -> bytes:
    got = b""
    while b"\r\n\r\n" not in got:
        data = c.recv(4096)
        if not data:
            break
        got += data
    return got


def _site(handle: Callable[[socket.socket, int], None]) -> int:
    """本机网站：每来一个连接，用 (连接, 第几个) 调 handle。"""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(8)

    def run():
        n = 0
        while True:
            c, _ = s.accept()
            n += 1
            threading.Thread(target=handle, args=(c, n), daemon=True).start()

    threading.Thread(target=run, daemon=True).start()
    return s.getsockname()[1]


@pytest.fixture
def proxy(tmp_path):
    got: list[Exchange] = []
    p = CaptureProxy(Authority(tmp_path / "ca"), got.append)
    p.start()
    yield p, got
    p.stop()


def _page(p: CaptureProxy) -> socket.socket:
    c = socket.create_connection(("127.0.0.1", p.port), 5)
    c.settimeout(5)
    return c


def _answer(c: socket.socket) -> bytes:
    """读一个完整的回应（或断开前收到的）。"""
    got = b""
    while not got.endswith(b"ok") and (data := c.recv(4096)):
        got += data
    return got


def _wait(got: list, n: int) -> None:
    end = time.time() + 5
    while len(got) < n and time.time() < end:
        time.sleep(0.01)
    assert len(got) >= n


def _drops_second(seen: list[bytes]):
    """第一个连接答完一次，第二个请求一到就断开；后面的连接正常答。"""
    def handle(c, n):
        while head := _head(c):
            seen.append(head.split()[0])
            if n == 1 and len(seen) > 1:
                c.close()
                return
            c.sendall(OK)
    return handle


@pytest.mark.parametrize("method, answered", [("GET", True), ("DELETE", False)])
def test_a_reused_connection_closed_by_the_site_is_retried_only_for_reads(proxy, method, answered):
    p, got = proxy
    seen: list[bytes] = []
    port = _site(_drops_second(seen))
    c = _page(p)
    c.sendall(f"GET http://127.0.0.1:{port}/a HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    assert _answer(c) == OK
    c.sendall(f"{method} http://127.0.0.1:{port}/b HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    assert _answer(c) == (OK if answered else b"")  # 不重发的：断开，不塞一个假的 502
    _wait(got, 2)
    assert seen.count(method.encode()) == (3 if answered else 1)
    assert bool(got[1].error) is not answered


def _reset(c, _n):
    _head(c)
    c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\1\0\0\0\0\0\0\0")
    c.close()


def _short(c, _n):
    _head(c)
    c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 99\r\n\r\n{\"a\":1")
    c.close()


def _bad_header(c, _n):
    _head(c)
    c.sendall(b"HTTP/1.1 200 OK\r\njunk\r\n\r\n")


@pytest.mark.parametrize("handle, status, body", [(_reset, 0, b""), (_short, 200, b'{"a":1'), (_bad_header, 0, b"")])
def test_a_broken_exchange_is_recorded_once_with_what_arrived(proxy, handle, status, body):
    p, got = proxy
    c = _page(p)
    c.sendall(f"GET http://127.0.0.1:{_site(handle)}/ HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    while c.recv(4096):
        pass
    _wait(got, 1)
    time.sleep(0.1)
    assert [(e.status, e.resp_body) for e in got] == [(status, body)] and got[0].error


def test_a_stream_the_page_closes_is_not_an_error(proxy):
    p, got = proxy

    def handle(c, _n):
        _head(c)
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n")
        try:
            while True:
                c.sendall(b"data: 1\n\n")
                time.sleep(0.02)
        except OSError:
            pass

    c = _page(p)
    c.sendall(f"GET http://127.0.0.1:{_site(handle)}/ HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    c.recv(4096)
    c.close()
    _wait(got, 2)
    assert got[-1].id == got[0].id and not got[-1].error


def test_plaintext_on_an_unusual_port_is_read_at_once(proxy):
    p, got = proxy
    port = _site(lambda c, _n: (_head(c), c.sendall(OK)))
    c = _page(p)
    c.sendall(f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\n\r\n".encode())
    assert b" 200 " in c.recv(4096)
    c.sendall(b"GET /chat HTTP/1.1\r\nHost: x\r\n\r\n")
    assert _answer(c) == OK
    _wait(got, 1)
    assert got[0].url == f"http://127.0.0.1:{port}/chat" and got[0].status == 200


def test_tls_on_an_unusual_port_is_still_opened(tmp_path):
    up = Authority(tmp_path / "up")
    server = up.context_for("localhost")
    big = b"x" * 300_000

    def handle(c, _n):
        with server.wrap_socket(c, server_side=True) as s:
            _head(s)
            s.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(big) + big)

    got: list[Exchange] = []
    p = CaptureProxy(Authority(tmp_path / "ca"), got.append,
                     upstream_ssl=ssl.create_default_context(cafile=str(tmp_path / "up" / "ca.pem")))
    p.start()
    try:
        for _ in range(5):
            c = _page(p)
            c.sendall(f"CONNECT localhost:{_site(handle)} HTTP/1.1\r\n\r\n".encode())
            c.recv(4096)
            t = ssl.create_default_context(cafile=str(tmp_path / "ca" / "ca.pem")).wrap_socket(
                c, server_hostname="localhost", suppress_ragged_eofs=True)
            t.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            out = b""
            while not out.endswith(big) and (data := t.recv(65536)):
                out += data
            assert out.endswith(big)
            t.close()
    finally:
        p.stop()
    assert [e.status for e in got] == [200] * 5


@pytest.mark.parametrize("answer", ["continue", "silent", "refuse"])
def test_a_request_that_asks_before_sending_its_body(proxy, answer):
    p, got = proxy
    bodies: list[bytes] = []

    def handle(c, _n):
        _head(c)
        if answer == "refuse":
            c.sendall(b"HTTP/1.1 413 Too Large\r\nContent-Length: 0\r\n\r\n")
            return
        if answer == "continue":
            c.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
        bodies.append(c.recv(99))
        c.sendall(OK)

    c = _page(p)
    c.sendall(f"POST http://127.0.0.1:{_site(handle)}/ HTTP/1.1\r\nHost: x\r\nExpect: 100-continue\r\n"
              "Content-Length: 4\r\n\r\n".encode())
    first = c.recv(4096)
    if answer == "refuse":
        assert first.startswith(b"HTTP/1.1 413") and c.recv(4096) == b""
    else:
        assert first.startswith(b"HTTP/1.1 100")
        c.sendall(b"body")
        assert _answer(c) == OK and bodies == [b"body"]
    _wait(got, 1)
    assert not got[0].error


@pytest.mark.parametrize("name, pack", [("gzip", gzip.compress), ("br", brotli.compress)])
def test_compressed_streams_and_cut_bodies_are_read_as_far_as_they_go(name, pack):
    raw = pack(b'data: {"a":1}\n\ndata: {"a":2}\n\n')
    s = EventSplitter("sse", name)
    out = [e for i in range(len(raw)) for e in s.feed(raw[i:i + 1])] + s.close()
    assert out == [b'{"a":1}', b'{"a":2}']
    text = json.dumps([{"n": i, "t": i * 2654435761 % 2**32} for i in range(40_000)]).encode()
    packed = pack(text) if name == "gzip" else pack(text, lgwin=16)  # 解压器最多扣着一个窗口没吐
    assert decode(packed, name) == text
    part = decode(packed[:len(packed) // 2], name)
    assert part and len(part) > len(text) // 4 and text.startswith(part)
    assert decode(b"not compressed", name) is None


def test_each_flushed_brotli_event_comes_out_at_once():
    c, s = brotli.Compressor(), EventSplitter("sse", "br")
    for i in range(3):
        assert s.feed(c.process(b"data: %d\n\n" % i) + c.flush()) == [b"%d" % i]


def test_raw_deflate_streams_are_read():
    import zlib
    z = zlib.compressobj(wbits=-15)
    raw = z.compress(b"data: hi\n\n") + z.flush()
    assert decode(raw, "deflate") == b"data: hi\n\n"
    assert EventSplitter("sse", "deflate").feed(raw) == [b"hi"]
