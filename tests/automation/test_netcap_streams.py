"""抓包：没有格式定义的 protobuf、按形状认记录、流式返回边收边拆、WebSocket 消息里的一条条。"""

from __future__ import annotations

import gzip
import json
import socket
import ssl
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cyber_worker.automation.netcap import protobuf, shapes
from cyber_worker.automation.netcap.certs import Authority
from cyber_worker.automation.netcap.model import Exchange, WsMessage
from cyber_worker.automation.netcap.proxy import CaptureProxy
from cyber_worker.automation.netcap.service import CaptureService
from cyber_worker.automation.netcap.stream_items import StreamItems
from cyber_worker.automation.netcap.streams import EventSplitter, mode_of
from cyber_worker.infra.sqlite.netcap_store import SqliteExchangeStore

NOW = int(datetime.now().timestamp())


# ---------- 造 protobuf（线上编码） ----------
def _varint(n: int) -> bytes:
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def pb(*fields: tuple[int, object]) -> bytes:
    out = b""
    for no, v in fields:
        if isinstance(v, int):
            out += _varint(no << 3) + _varint(v)
        else:
            raw = v.encode() if isinstance(v, str) else v
            out += _varint(no << 3 | 2) + _varint(len(raw)) + raw
    return out


def chat(uid: int, name: str, said: str, t: int) -> bytes:
    user = pb((1, uid), (3, name), (4, pb((1, f"https://img.example.com/{uid}.jpg"))))
    return pb((2, user), (3, said), (4, t))


def frame(method: str, payload: bytes, gz: bool = False) -> bytes:
    """一条推送：外层（压缩的）响应里有一串 {类型名, 内容}。"""
    resp = pb((1, pb((1, method), (2, payload))), (5, 1))
    return pb((1, 7), (8, gzip.compress(resp) if gz else resp))


# ---------- protobuf ----------
def test_protobuf_decodes_without_a_schema():
    tree = protobuf.decode(chat(1001, "张三", "主播唱得真好", NOW))
    assert tree["3"] == "主播唱得真好" and tree["4"] == NOW
    assert tree["2"]["3"] == "张三" and tree["2"]["4"]["1"].startswith("https://")
    assert protobuf.decode(pb((1, "a"), (1, "b")))["1"] == ["a", "b"]  # 重复字段是列表


def test_protobuf_unwraps_gzip_and_grpc_frames():
    inner = protobuf.decode(frame("WebcastChatMessage", chat(1, "李四", "来了来了", NOW), gz=True))
    assert inner["8"]["1"]["1"] == "WebcastChatMessage"  # 压缩的子消息解开了
    msg = chat(2, "王五", "666", NOW)
    framed = b"\x00" + len(msg).to_bytes(4, "big") + msg + b"\x80" + (4).to_bytes(4, "big") + b"ok\r\n"
    assert protobuf.parse(framed)[0]["3"] == "666"  # gRPC 帧：尾部信息不算


def test_text_and_random_bytes_are_not_protobuf():
    assert protobuf.parse("这只是一句话".encode()) == []
    assert protobuf.parse(bytes(range(200, 256))) == []


# ---------- 按形状认 ----------
def test_shapes_find_who_said_what_in_a_repeated_list():
    body = pb(*[(1, chat(1000 + i, n, s, NOW - i)) for i, (n, s) in
                enumerate([("张三", "这一段讲得很清楚"), ("李四", "第二遍才看懂"), ("王五", "周末徒步群里推荐的")])],
              (2, "next-cursor-abcdef1234"))
    items = shapes.items_in(protobuf.parse(body))
    assert [(i["who"], i["text"]) for i in items] == [("张三", "这一段讲得很清楚"), ("李四", "第二遍才看懂"),
                                                    ("王五", "周末徒步群里推荐的")]
    assert items[0]["avatar"] == "https://img.example.com/1000.jpg" and items[0]["at"]


def test_service_reads_protobuf_api_bodies(tmp_path):
    svc = CaptureService(tmp_path, SqliteExchangeStore(tmp_path / "db"))
    body = pb(*[(1, chat(i, f"用户{i}", f"第{i}条评论写得挺长的", NOW)) for i in range(1, 5)])
    ex = Exchange(id="p1", started=time.time(), method="GET", url="https://api.example.com/reply.v1/List",
                  req_headers=[("Referer", "https://www.example.com/v/1")],
                  resp_headers=[("Content-Type", "application/x-protobuf")], resp_body=body, status=200)
    c = svc.captured(ex)
    assert len(c.items) == 4 and c.items[0]["who"] == "用户1" and c.content == "post"


# ---------- 流里的消息 ----------
def test_stream_items_learn_from_several_messages():
    s = StreamItems()
    got: list[dict] = []
    lines = [("张三", "来了来了"), ("李四", "主播唱得真好"), ("王五", "这首歌叫什么")]
    for i, (name, said) in enumerate(lines):
        got += s.feed("ws1", WsMessage(time.time(), False, 2, 0, frame("WebcastChatMessage",
                                                                     chat(10 + i, name, said, NOW), gz=True)))
        got += s.feed("ws1", WsMessage(time.time(), False, 2, 0, frame("WebcastGiftMessage", pb((2, pb((1, 9))), (6, 3)))))
    assert [(i["who"], i["text"]) for i in got] == lines  # 第一条一出现第二条就能定列，礼物不算
    assert all(i["kind"] == "弹幕" for i in got)  # 带方法名的直播帧按方法名分种类
    again = s.feed("ws1", WsMessage(time.time(), False, 2, 0, frame("WebcastChatMessage", chat(10, "张三", "来了来了", NOW))))
    assert again == []  # 同一条不重复交出


def test_stream_items_read_named_json_one_per_message():
    s = StreamItems()
    msg = {"type": "chat", "user": {"nickname": "张三", "avatar": "https://img.example.com/a.jpg"},
           "content": "今天的直播几点开始", "ts": NOW}
    got = s.feed("ws2", WsMessage(time.time(), False, 1, 0, json.dumps(msg, ensure_ascii=False).encode()))
    assert got and got[0]["who"] == "张三" and got[0]["text"] == "今天的直播几点开始"
    mine = json.dumps({"content": "发出去的不算", "user": {"nickname": "我"}}).encode()
    assert s.feed("ws2", WsMessage(time.time(), True, 1, 0, mine)) == []  # 网页自己发出去的不算


# ---------- 流式返回 ----------
def test_event_splitter_handles_sse_lines_and_gzip():
    sp = EventSplitter("sse")
    assert sp.feed(b"event: msg\ndata: {\"a\"") == []
    assert sp.feed(b": 1}\n\ndata: x\ndata: y\n\n") == [b'{"a": 1}', b"x\ny"]
    assert sp.feed(b"data: last") == [] and sp.close() == [b"last"]
    z = gzip.compress(b'{"n": 1}\n{"n": 2}\n')
    lines = EventSplitter("lines", "gzip")
    assert lines.feed(z[:10]) + lines.feed(z[10:]) == [b'{"n": 1}', b'{"n": 2}']
    assert mode_of("text/event-stream") == "sse" and mode_of("application/json") == ""


class _Stream(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for name, said in (("张三", "开播了"), ("李四", "终于等到了")):
            ev = ("data: " + json.dumps({"user": {"nickname": name}, "content": said, "ts": NOW},
                                        ensure_ascii=False) + "\n\n").encode()
            self.wfile.write(b"%x\r\n%s\r\n" % (len(ev), ev))
            self.wfile.flush()
            time.sleep(0.3)
        self.wfile.write(b"0\r\n\r\n")


def test_proxy_reports_sse_events_before_the_stream_ends(tmp_path):
    up = Authority(tmp_path / "upstream")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Stream)
    httpd.socket = up.context_for("localhost").wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    seen: list[tuple[float, str]] = []
    exchanges: list[Exchange] = []
    events: list[tuple[float, WsMessage]] = []
    proxy = CaptureProxy(Authority(tmp_path / "ca"), lambda ex: (exchanges.append(ex), seen.append((time.time(), "ex"))),
                         lambda _id, m: events.append((time.time(), m)),
                         upstream_ssl=ssl.create_default_context(cafile=str(tmp_path / "upstream" / "ca.pem")))
    port = proxy.start()
    try:
        s = socket.create_connection(("127.0.0.1", port), 5)
        s.sendall(f"CONNECT localhost:{httpd.server_address[1]} HTTP/1.1\r\n\r\n".encode())
        assert s.recv(1024).startswith(b"HTTP/1.1 200")
        c = ssl.create_default_context(cafile=str(tmp_path / "ca" / "ca.pem")).wrap_socket(s, server_hostname="localhost")
        c.sendall(b"GET /live HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        out = b""
        c.settimeout(5)
        while b"\r\n0\r\n\r\n" not in out and (got := c.recv(65536)):
            out += got
        c.close()
        end = time.time() + 3
        while len(exchanges) < 2 and time.time() < end:
            time.sleep(0.05)
    finally:
        proxy.stop()
        httpd.shutdown()
    assert "终于等到了".encode() in out  # 网页照样收到
    assert [json.loads(m.data)["content"] for _t, m in events] == ["开播了", "终于等到了"]
    assert events[0][0] < seen[-1][0] - 0.2  # 第一条事件在流结束之前就交出来了
    assert exchanges[0].id == exchanges[-1].id  # 先记一条，结束时同一条再记一次


def test_store_adds_stream_items_and_keeps_count(tmp_path):
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path / "svc", store)
    ex = Exchange(id="s1", started=time.time(), method="GET", url="https://live.example.com/sse",
                  resp_headers=[("Content-Type", "text/event-stream")], status=200)
    store.put(svc.captured(ex))
    store.add_items("s1", [{"kind": "message", "who": "张三", "text": "开播了"}])
    store.put(svc.captured(ex))  # 流结束再记一次：条数不被冲掉
    assert store.detail("s1")["items"] == 1 and store.detail("s1")["content"] == "message"
    assert store.items(exchange_id="s1")[0]["text"] == "开播了"
