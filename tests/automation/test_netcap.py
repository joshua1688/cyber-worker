"""抓包（automation/netcap）：证书、代理转发（本机 HTTPS 服务器来回一遍）、WebSocket 帧、分类、认内容、存储、对回屏上读到的。"""

from __future__ import annotations

import gzip
import json
import socket
import ssl
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from cyber_worker.automation.netcap import classify, har, merge, records, redact, replay, sites
from cyber_worker.automation.netcap.certs import Authority
from cyber_worker.automation.netcap.model import Exchange
from cyber_worker.automation.netcap.proxy import CaptureProxy, Interceptor
from cyber_worker.automation.netcap.query import Query, from_dict
from cyber_worker.automation.netcap.service import CaptureService
from cyber_worker.automation.netcap.wsframes import FrameReader
from cyber_worker.infra.sqlite.netcap_store import SqliteExchangeStore

COMMENTS = {"code": 0, "data": {"replies": [
    {"rpid": 11, "member": {"uname": "张三", "avatar": "https://img.example.com/a.jpg"},
     "content": {"message": "这一段讲得很清楚，第二遍才看懂后面那个例子"}, "ctime": 1765000000, "like": 12,
     "replies": [{"rpid": 12, "parent": 11, "member": {"uname": "李四", "avatar": "https://img.example.com/b.jpg"},
                  "content": {"message": "同感，后面那个例子确实要多看一遍"}, "ctime": 1765000100, "like": 3}]},
    {"rpid": 13, "member": {"uname": "王五", "avatar": "https://img.example.com/c.jpg"},
     "content": {"message": "周末徒步群里有人推荐的，果然不错"}, "ctime": 1765000200, "like": 5},
]}}


# ---------- 证书 ----------
def test_authority_signs_leaf_trusted_by_its_ca(tmp_path):
    ca = Authority(tmp_path / "ca")
    assert (tmp_path / "ca" / "ca.pem").exists()
    assert oct((tmp_path / "ca" / "ca.key").stat().st_mode & 0o777) == "0o600"
    pem = (tmp_path / "ca" / "ca.pem").read_bytes()
    Authority(tmp_path / "ca")  # 第二次接着用同一张根证书，不重新生成
    assert (tmp_path / "ca" / "ca.pem").read_bytes() == pem
    server = ca.context_for("example.test")
    client = ssl.create_default_context(cafile=str(tmp_path / "ca" / "ca.pem"))
    a, b = socket.socketpair()
    out: dict = {}

    def serve():
        with server.wrap_socket(a, server_side=True) as s:
            out["got"] = s.recv(5)

    t = threading.Thread(target=serve)
    t.start()
    with client.wrap_socket(b, server_hostname="example.test") as c:
        c.sendall(b"hello")
    t.join(5)
    assert out["got"] == b"hello"


# ---------- 代理来回一遍 ----------
class _Site(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = gzip.compress(json.dumps(COMMENTS).encode())
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n)
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        for part in (b"echo:", data):
            self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
        self.wfile.write(b"0\r\n\r\n")


@pytest.fixture
def site(tmp_path):
    """本机 HTTPS 网站：证书用另一张根证书签（代理用这张去信它）。"""
    upstream_ca = Authority(tmp_path / "upstream")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    httpd.socket = upstream_ca.context_for("localhost").wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], ssl.create_default_context(cafile=str(tmp_path / "upstream" / "ca.pem"))
    httpd.shutdown()


def _through(port: int, ca_file: Path, target_port: int, req: bytes) -> bytes:
    """当浏览器：CONNECT 到代理，再按代理的根证书握手，发一个请求，读完回应。"""
    s = socket.create_connection(("127.0.0.1", port), 5)
    s.sendall(f"CONNECT localhost:{target_port} HTTP/1.1\r\nHost: localhost:{target_port}\r\n\r\n".encode())
    assert s.recv(1024).startswith(b"HTTP/1.1 200")
    c = ssl.create_default_context(cafile=str(ca_file)).wrap_socket(s, server_hostname="localhost")
    c.sendall(req)
    out = b""
    c.settimeout(5)
    while True:
        try:
            got = c.recv(65536)
        except TimeoutError:
            break
        if not got:
            break
        out += got
        if b"\r\n0\r\n\r\n" in out or (b"Content-Length" in out and out.count(b"\r\n\r\n") and len(out.split(b"\r\n\r\n", 1)[1])
                                         >= int(out.split(b"Content-Length: ")[1].split(b"\r\n")[0])):
            break
    c.close()
    return out


def test_proxy_relays_and_records_https(tmp_path, site):
    target, upstream_ssl = site
    ca = Authority(tmp_path / "ca")
    got: list[Exchange] = []
    proxy = CaptureProxy(ca, got.append, upstream_ssl=upstream_ssl)
    port = proxy.start()
    try:
        raw = _through(port, tmp_path / "ca" / "ca.pem", target,
                       b"GET /x/reply?oid=1 HTTP/1.1\r\nHost: localhost\r\nAccept-Encoding: gzip, br, zstd\r\n"
                       b"Referer: https://www.example.com/video/1\r\nConnection: close\r\n\r\n")
        head, body = raw.split(b"\r\n\r\n", 1)
        assert b" 200 " in head.split(b"\r\n")[0]
        assert json.loads(gzip.decompress(body)) == COMMENTS  # 网页收到的和网站发的一字不差
        raw = _through(port, tmp_path / "ca" / "ca.pem", target,
                       b"POST /send HTTP/1.1\r\nHost: localhost\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello")
        assert b"echo:" in raw and b"hello" in raw
        end = time.time() + 5
        while len(got) < 2 and time.time() < end:
            time.sleep(0.05)
    finally:
        proxy.stop()
    first, second = got[0], got[1]
    assert first.method == "GET" and first.status == 200 and first.url.startswith("https://localhost:")
    assert json.loads(gzip.decompress(first.resp_body)) == COMMENTS
    sent = {k.lower(): v for k, v in first.req_headers}
    assert "zstd" not in sent.get("accept-encoding", "")  # 解不开的压缩从请求里去掉；br 装了 brotli 就留着
    assert second.req_body == b"hello" and b"echo:" in second.resp_body


def test_interceptor_answers_without_upstream(tmp_path):
    class Block(Interceptor):
        def on_request(self, ex):
            ex.status, ex.reason, ex.resp_headers, ex.resp_body = 403, "Blocked", [("Content-Type", "text/plain")], b"no"
            return ex

    got: list[Exchange] = []
    proxy = CaptureProxy(Authority(tmp_path / "ca"), got.append, interceptors=[Block()])
    port = proxy.start()
    try:
        s = socket.create_connection(("127.0.0.1", port), 5)
        s.sendall(b"GET http://nowhere.invalid/a HTTP/1.1\r\nHost: nowhere.invalid\r\nConnection: close\r\n\r\n")
        s.settimeout(5)
        raw = s.recv(4096)
    finally:
        proxy.stop()
    assert raw.startswith(b"HTTP/1.1 403") and raw.endswith(b"no")
    assert got and got[0].status == 403


# ---------- WebSocket 帧 ----------
def _frame(payload: bytes, opcode=1, mask=True, fin=True, rsv1=False) -> bytes:
    b0 = (0x80 if fin else 0) | (0x40 if rsv1 else 0) | opcode
    key = b"\x01\x02\x03\x04"
    n = len(payload)
    head = bytes([b0, (0x80 if mask else 0) | (n if n < 126 else 126)]) + (n.to_bytes(2, "big") if n >= 126 else b"")
    if mask:
        return head + key + bytes(c ^ key[i % 4] for i, c in enumerate(payload))
    return head + payload


def test_ws_frames_unmask_join_and_inflate():
    r = FrameReader(from_client=True)
    data = _frame(b"hel", fin=False) + _frame(b"lo", opcode=0) + _frame(b"", opcode=9)
    msgs = r.feed(data[:4]) + r.feed(data[4:])
    assert [m.data for m in msgs] == [b"hello"]
    d = FrameReader(from_client=False, deflate=True)
    comp = zlib.compressobj(wbits=-15)
    packed = comp.compress(b'{"msg":"hi"}') + comp.flush(zlib.Z_SYNC_FLUSH)
    assert [m.data for m in d.feed(_frame(packed[:-4], mask=False, rsv1=True))] == [b'{"msg":"hi"}']


# ---------- 分类 ----------
def test_kinds_sites_and_redaction():
    assert classify.kind_of("https://a.com/x.js", [], [("Content-Type", "text/javascript")], False) == "script"
    assert classify.kind_of("https://a.com/api", [("Sec-Fetch-Dest", "empty")], [("Content-Type", "application/json")],
                            False) == "api"
    assert classify.kind_of("https://a.com/p.webp", [], [], False) == "image"
    assert sites.site_of("api.bilibili.com") == "bilibili.com"
    assert sites.site_of("www.bbc.co.uk") == "bbc.co.uk"
    assert sites.kind_of_site("www.bilibili.com") == "视频"
    assert redact.headers([("Cookie", "a=1"), ("Accept", "x")]) == [("Cookie", redact.MASK), ("Accept", "x")]
    assert "abc" not in redact.url("https://a.com/x?access_token=abc&page=2") and "page=2" in redact.url(
        "https://a.com/x?access_token=abc&page=2")


def test_records_find_comments_with_replies():
    kind, items = records.items_of(json.dumps(COMMENTS).encode(), None)
    assert kind == "comment"
    first = next(i for i in items if i["who"] == "张三")
    assert first["avatar"].endswith("a.jpg") and first["likes"] == 12 and first["at"]
    reply = next(i for i in items if i["who"] == "李四")
    assert str(reply["parent"]) == str(first["id"])


def test_records_read_embedded_page_state():
    page = ("<html><script>window.__INITIAL_STATE__=" + json.dumps(COMMENTS) + ";</script></html>").encode()
    kind, items = records.items_of(page, None, page=True)
    assert kind == "comment" and any(i["who"] == "王五" for i in items)


def test_query_from_dict():
    q = from_dict({"text": "reply", "kinds": "api,image", "scopes": ["resp_body", "nope"], "status_from": 400,
                   "limit": 99999})
    assert q.kinds == {"api", "image"} and q.scopes == {"resp_body"} and q.limit == 5000 and q.status_from == 400
    assert q.matcher()("…REPLY…") and not Query(text="x", case=True).matcher()("X")


# ---------- 存储 + 服务整理 ----------
def _exchange(i: str, url: str, body: bytes, mime="application/json", referer="https://www.example.com/v/1") -> Exchange:
    return Exchange(id=i, started=time.time(), method="GET", url=url,
                    req_headers=[("Referer", referer), ("Cookie", "sid=1")], status=200, reason="OK",
                    resp_headers=[("Content-Type", mime), ("Content-Encoding", "gzip")], resp_body=gzip.compress(body),
                    resp_size=len(body), kept=True, ended=time.time() + 0.1)


def test_service_classifies_and_store_queries(tmp_path):
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    c = svc.captured(_exchange("a" * 16, "https://api.example.com/x/reply?oid=1", json.dumps(COMMENTS).encode()))
    assert c.kind == "api" and c.content == "comment" and c.site == "example.com" and c.page_site == "example.com"
    assert c.body == json.dumps(COMMENTS).encode()
    store.put(c)
    store.put(svc.captured(_exchange("b" * 16, "https://img.example.com/a.jpg", b"\xff\xd8", mime="image/jpeg")))
    files = list((tmp_path / "bodies").rglob("*.body"))
    assert files and all(f.relative_to(tmp_path / "bodies").parts[1] == "example.com" for f in files)
    assert [r.id for r in store.rows(Query(kinds={"api"}))] == ["a" * 16]
    assert [r.id for r in store.rows(Query(text="张三", scopes={"resp_body"}))] == ["a" * 16]
    assert store.items(site="example.com", content="comment")[0]["who"]
    s = store.summary()
    assert s["kinds"]["api"] == 1 and s["contents"]["comment"] >= 3
    doc = har.to_har([store.detail("a" * 16)], store.body, store.request_body)
    entry = doc["log"]["entries"][0]
    assert entry["request"]["headers"][1]["value"] == redact.MASK  # 导出遮住登录凭证，正文原样
    assert json.loads(entry["response"]["content"]["text"]) == COMMENTS
    assert store.prune(time.time() + 86400 * 2) == 2 and not store.rows(Query())


# ---------- 对回屏上读到的 ----------
def test_merge_fills_screen_feed_from_api():
    _, items = records.items_of(json.dumps(COMMENTS).encode(), None)
    feed = [{"who": "张三", "text": "这一段讲得很清楚，第二遍才看懂…", "time": "3小时前"},
            {"who": "", "text": "同感，后面那个例子确实要多看一遍"},
            {"who": "路人", "text": "屏上有、接口里没有的一条"}]
    out, left = merge.with_api(feed, [records.public(i) for i in items])
    assert out[0]["text"].endswith("例子") and out[0]["likes"] == 12 and out[0]["avatar"].endswith("a.jpg")
    assert out[1]["who"] == "李四" and out[1]["parent"] == 0
    assert "api" not in out[2] and left == 1


# ---------- 数据写在 HTML 里 ----------
HN_LIKE = b"""<html><body><table class="comment-tree">
<tr class="athing comtr" id="101"><td><span class="comhead"><a href="user?id=zhangsan">zhangsan</a>
 <span class="age" title="2026-12-12T22:31:31"><a href="item?id=101">6 hours ago</a></span></span>
 <div class="comment"><div class="commtext c00">The first comment with enough words</div></div></td></tr>
<tr class="athing comtr" id="102"><td><span class="comhead"><a href="user?id=lisi">lisi</a>
 <span class="age" title="2026-12-12T23:00:00"><a href="item?id=102">5 hours ago</a></span></span>
 <div class="comment"><div class="commtext c00">A reply that says something else</div></div></td></tr>
</table><ul class="nav"><li><a href="/news">news</a></li><li><a href="/past">past</a></li></ul></body></html>"""

PARTIAL = b"""<shreddit-comment author="Z0rkon" thingid="t1_a" score="265" created="2026-12-12T21:44:39+00:00">
<div slot="comment"><p>I think the real question is what it is</p></div>
<shreddit-comment author="commie90" thingid="t1_b" parentid="t1_a" score="29" created="2026-12-12T22:39:12+00:00">
<div slot="comment"><p>Yup, same here with my parents</p></div></shreddit-comment>
<shreddit-comment author="PerpetuallySticky" thingid="t1_c" parentid="t1_a" score="9" created="2026-12-12T22:50:00+00:00">
<div slot="comment"><p>Three passive things my parents did</p></div></shreddit-comment>
</shreddit-comment>
<shreddit-comment author="other" thingid="t1_d" score="4" created="2026-12-12T22:44:00+00:00">
<div slot="comment"><p>Another top level comment here</p></div></shreddit-comment>"""


def test_html_rows_become_records():
    _kind, items = records.items_of(HN_LIKE, None, page=True)
    assert [(i["who"], i["at"][:16]) for i in items] == [("zhangsan", "2026-12-12T22:31"), ("lisi", "2026-12-12T23:00")]
    assert items[0]["text"].startswith("The first comment") and items[0]["id"] == "101"


def test_html_fragment_keeps_nesting():
    kind, items = records.items_of(PARTIAL, None)
    by = {i["who"]: i for i in items}
    assert kind == "comment" and by["Z0rkon"]["likes"] == 265 and by["Z0rkon"]["text"].startswith("I think")
    assert by["commie90"]["parent"] == "t1_a" and by["other"].get("parent") is None


# ---------- 接口说要登录 ----------
def test_refusal_needs_login_words_and_a_failure():
    from cyber_worker.automation.netcap import login

    said = json.dumps({"code": -101, "message": "账号未登录"}).encode()
    assert login.refusal("https://api.example.com/x/v2/reply/reply?oid=1", 200, said).said == "账号未登录"
    assert login.refusal("https://api.example.com/x/web-interface/nav", 200, said) is None  # 只问我是谁
    ok = json.dumps({"code": 0, "message": "请登录后体验更多"}).encode()
    assert login.refusal("https://api.example.com/x/v2/reply", 200, ok) is None
    assert login.refusal("https://api.example.com/feed", 401, b"").status == 401
    assert login.refusal("https://api.example.com/feed", 500, b'{"error": "timeout"}') is None


def test_read_asks_to_log_in_once(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.automation.agent.tools.network import LOGIN_ASK, NetworkTools

    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    refused = json.dumps({"code": -101, "message": "账号未登录"}).encode()
    store.put(svc.captured(_exchange("c" * 16, "https://api.example.com/x/v2/reply/reply?oid=1", refused)))
    store.put(svc.captured(_exchange("d" * 16, "https://api.example.com/x/web-interface/nav", refused)))
    assert [r.said for r in svc.refusals("example.com", 0)] == ["账号未登录"]

    tools = NetworkTools()
    tools.netcap = SimpleNamespace(running=True, flush=lambda: None, refusals=svc.refusals)
    driver = SimpleNamespace(page_url=lambda: "https://www.example.com/v/1")
    run = SimpleNamespace(talk=[])
    note = tools._login_note(run, driver, wall=False)
    assert note.startswith(LOGIN_ASK[:8]) and "账号未登录" in note and "more: true" in note
    run.talk.append({"q": "要登录才能看全部评论，要不要登录？", "you": "扫好了"})
    assert tools._login_note(run, driver, wall=False) == ""  # 登录前被拒的不再算
    assert "照实说" in tools._login_note(run, driver, wall=True)
    tools.netcap = None
    assert tools._login_note(SimpleNamespace(talk=[]), driver, wall=False) == ""
    assert "画面上写着" in tools._login_note(SimpleNamespace(talk=[]), driver, wall=True)


# ---------- 翻页：看出后面还有、照着要下一页 ----------
def test_paging_kinds():
    from cyber_worker.automation.netcap import paging

    cur = paging.of("https://api.example.com/reply?oid=1&next=0",
                    json.dumps({"data": {"cursor": {"is_end": False, "next": 21, "all_count": 554}}}).encode(), 20)
    assert cur.more and cur.kind == "cursor" and cur.total == 554 and cur.param == "next" and cur.next_value == "21"
    assert "next=21" in paging.next_url("https://api.example.com/reply?oid=1&next=0", cur)
    page = paging.of("https://api.example.com/list?pn=2&ps=20", json.dumps({"total": 100, "list": []}).encode(), 20)
    assert page.kind == "page" and page.next_value == "3" and page.more
    last = paging.of("https://api.example.com/list?pn=5&ps=20", json.dumps({"total": 100}).encode(), 20)
    assert last is not None and not last.more
    signed = paging.of("https://api.example.com/r?pn=1&w_rid=ab&wts=1", json.dumps({"has_more": 1}).encode(), 20)
    assert signed.more and signed.signed and "签名" in signed.words()
    assert paging.of("https://example.com/a", b"<html></html>", 0) is None
    nested = paging.Paging(more=True, total=None, got=20, param="pagination_str", kind="cursor", next_value="CAES")
    url = paging.next_url('https://api.example.com/r?pagination_str={"offset":"old"}&pn=1', nested)
    assert "pagination_str=%7B%22offset%22%3A%22CAES%22%7D" in url


def test_fetch_more_follows_cursor(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlsplit

    from cyber_worker.automation.netcap import service as svc_mod

    seen_cookies = []

    class Pages(BaseHTTPRequestHandler):
        def do_GET(self):
            n = int(parse_qs(urlsplit(self.path).query).get("next", ["0"])[0])
            seen_cookies.append(self.headers.get("Cookie"))
            body = json.dumps({"data": {"cursor": {"is_end": n >= 40, "next": n + 20, "all_count": 60},
                                        "replies": [{"rpid": n + i, "member": {"uname": f"用户{n + i}"},
                                                     "content": {"message": f"第 {n + i} 条评论，说点什么"},
                                                     "ctime": 1797000000} for i in range(20)]}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}/x/v2/reply?oid=1&next=0"
        store = SqliteExchangeStore(tmp_path)
        svc = CaptureService(tmp_path, store)
        first = replay.get(base, [("Cookie", "SESSDATA=1"), ("Referer", "http://127.0.0.1/v/1")])
        first.id = "e" * 16
        store.put(svc.captured(first))
        items, pages, why = svc.fetch_more("e" * 16, pages=5, limit=100, pause=0)
        assert pages == 2 and len(items) == 40 and items[0]["who"] == "用户20" and "到头" in why
        assert seen_cookies[-1] == "SESSDATA=1"  # 带着原来的登录状态
        assert svc.fetch_more("e" * 16, pages=5, limit=10, pause=0)[0][-1]["who"] == "用户29"
    finally:
        httpd.shutdown()
    assert svc_mod.PAUSE > 0


def test_click_capture_follows_click_rules():
    from cyber_worker.engine.planner.checks import RULES
    from cyber_worker.engine.planner.situation import Rejected, Situation

    s = Situation(task="看评论", screen=(("e1", "展开 12 条回复"),))
    assert RULES["click_capture"]("click_capture", {"target": "e1"}, s)["wait"] == 4
    with pytest.raises(Rejected):
        RULES["click_capture"]("click_capture", {"target": "e9"}, s)


def test_cards_without_an_author_are_not_posts():
    cards = {"data": {"list": [{"id": i, "desc": f"第 {i} 个推荐视频的介绍文字", "url": f"https://x.invalid/v/{i}"}
                               for i in range(5)]}}
    kind, items = records.items_of(json.dumps(cards).encode(), None)
    assert items and kind != "post"  # 没写是谁的一串卡片（推荐视频、新闻）不算「动态」


def test_a_login_page_instead_of_content_is_a_refusal():
    from cyber_worker.automation.netcap import login
    page = '<!doctype html><title>登录 - 知乎</title><form><input type="password"></form>'.encode()
    assert login.refusal("https://x.invalid/question/1", 200, page).said == "回来的是登录页"
    help_page = "<title>登录页的帮助</title><p>怎么找回账号</p>".encode()
    assert login.refusal("https://x.invalid/question/1", 200, help_page) is None  # 没有登录框：只是讲登录的页面


def test_signed_api_pages_come_from_the_page_itself(tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlsplit

    class Pages(BaseHTTPRequestHandler):
        def do_GET(self):
            q = parse_qs(urlsplit(self.path).query)
            n = int(q.get("next", ["0"])[0])
            if n and q.get("w_rid") == ["aa"]:  # 签名对不上（旧签名配新游标）
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = json.dumps({"data": {"cursor": {"is_end": False, "next": n + 20},
                                        "replies": [{"rpid": n + i, "member": {"uname": f"用户{n + i}"},
                                                     "content": {"message": f"第 {n + i} 条评论，说点什么"},
                                                     "ctime": 1797000000} for i in range(20)]}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        api = f"http://127.0.0.1:{httpd.server_port}/x/v2/reply"
        store = SqliteExchangeStore(tmp_path)
        svc = CaptureService(tmp_path, store)
        first = replay.get(f"{api}?next=0&w_rid=aa&wts=1", [("Referer", "https://www.example.com/video/1")])
        first.id = "f" * 16
        store.put(svc.captured(first))
        asked = []

        def page_scrolls(url, pages, enough, stop):  # 网页自己带着新签名要下一页
            asked.append(url)
            for n in (20, 40):
                store.put(svc.captured(replay.get(f"{api}?next={n}&w_rid=b{n}&wts=2", [])))
            return "网页滚到底了"

        svc.page_scroller = page_scrolls
        items, pages, why = svc.fetch_more("f" * 16, pages=2, limit=100, pause=0)
        assert asked == ["https://www.example.com/video/1"] and len(items) == 40 and pages == 2
        assert items[0]["who"] == "用户20" and "后台网页" in why
    finally:
        httpd.shutdown()


def test_snake_case_text_fields_and_api_path_kind():
    body = json.dumps({"data": [{"comment_id": str(i), "comment_info": {"comment_content": f"第 {i} 条评论的正文内容",
                                                                    "ctime": 1797000000, "digg_count": i},
                                 "user_info": {"user_name": f"用户{i}"}} for i in range(5)]}).encode()
    kind, items = records.items_of(body, url="https://api.example.com/interact_api/v1/comment/list")
    assert kind == "comment" and len(items) == 5
    assert items[1]["who"] == "用户1" and items[1]["text"] == "第 1 条评论的正文内容"
    assert records.items_of(json.dumps({"x": [{"content_type": "a", "name": "b"}] * 3}).encode())[1] == []


def test_login_refusal_of_a_write_request_is_not_a_wall(tmp_path):
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    for i, (url, body) in enumerate((("https://api.example.com/growth/v1/add_point_report", b'{"point": 1}'),
                                     ("https://api.example.com/comment/list", b'{"cursor": "0"}'))):
        ex = Exchange(id=f"{i:016x}", started=time.time(), method="POST", url=url,
                      req_headers=[("Content-Type", "application/json"), ("Referer", "https://www.example.com/p/1")],
                      req_body=body, req_size=len(body), status=200,
                      resp_headers=[("Content-Type", "application/json")],
                      resp_body=b'{"err_no": 403, "err_msg": "must login"}', resp_size=40, kept=True)
        store.put(svc.captured(ex))
    got = svc.refusals("example.com", time.time() - 60)
    assert [r.url for r in got] == ["https://api.example.com/comment/list"]


def test_own_ids_parents_and_duplicate_replies():
    """评论列表：文章 id 每条都一样不是自己的；回复的 id 是同前缀的 reply_id，上级是 reply_comment_id；
    同一条回复放了两份（一份带名字）合成一条；被回复的人的签名不是正文。"""
    reply = {"reply_id": "r1", "reply_comment_id": "c1", "item_id": "A", "reply_content": "回复的正文写在这里",
             "ctime": 1797000000}
    data = {"data": [{"comment_id": f"c{i}", "comment_info": {
        "comment_id": f"c{i}", "item_id": "A", "comment_content": f"第 {i} 条评论正文", "ctime": 1797000000,
        "comment_replys": [reply] if i == 1 else []},
        "user_info": {"user_name": f"用户{i}"},
        "reply_infos": [{"reply_id": "r1", "reply_info": {**reply}, "user_info": {"user_name": "回复的人"},
                         "reply_user": {"description": "被回复的人很长很长很长的个人签名不该当正文"}}] if i == 1 else []}
        for i in range(3)]}
    _, items = records.items_of(json.dumps(data).encode(), url="https://x.invalid/comment/list")
    ids = [i["id"] for i in items]
    assert ids.count("r1") == 1 and {"c0", "c1", "c2"} <= set(ids)
    r = next(i for i in items if i["id"] == "r1")
    assert r["parent"] == "c1" and r["who"] == "回复的人" and r["text"] == "回复的正文写在这里"


def test_rich_text_segments_and_side_loaded_authors():
    """正文拆成富文本片段、作者只写 id（名字在另一张人表里）：连起来、对上名字，人表本身不算内容。"""
    data = {"user_list": [{"id": 1, "name": "a1", "name_show": "张三", "portrait": "x"},
                          {"id": 2, "name": "b2", "name_show": "李四", "portrait": "y"}],
            "post_list": [{"id": 11, "author_id": 1, "time": 1797215998, "agree": {"agree_num": 3},
                           "content": [{"type": 0, "text": "周末去徒步吧"}, {"type": 2, "text": "image_emoticon3"}],
                           "sub_post_list": {"sub_post_list": [
                               {"id": 21, "author_id": 2, "time": 1797216998,
                                "content": [{"type": 0, "text": "好啊，几点出发"}]}]}},
                          {"id": 12, "author_id": 2, "time": 1797217998,
                           "content": [{"type": 0, "text": "我带"}, {"type": 0, "text": "水和吃的"}]}]}
    _kind, items = records.items_of(json.dumps(data).encode())
    got = [(it["who"], it["text"], it["kind"]) for it in items]
    assert ("张三", "周末去徒步吧[表情]", "post") in got and ("李四", "我带水和吃的", "post") in got
    reply = next(it for it in items if it["text"] == "好啊，几点出发")
    assert reply["who"] == "李四" and reply["parent"] == "11" and reply["kind"] == "comment"
    assert not any(it.get("who") in ("a1", "b2") or it.get("title") in ("a1", "张三") for it in items)
    assert next(it for it in items if it["who"] == "张三")["likes"] == 3


def test_a_list_of_messages_is_not_taken_for_text_segments():
    data = {"list": [{"text": "第一条消息内容", "user_name": "张三", "ctime": 1797215998},
                     {"text": "第二条消息内容", "user_name": "李四", "ctime": 1797216998}]}
    _kind, items = records.items_of(json.dumps(data).encode())
    assert [it["who"] for it in items] == ["张三", "李四"]


def test_data_fetched_with_a_script_content_type_is_kept_as_data():
    from cyber_worker.automation.netcap.proxy import keep_body
    js = [("Content-Type", "application/x-javascript;charset=utf-8")]
    assert classify.kind_of("https://x.example/c/f/pb/page_pc", [("Sec-Fetch-Dest", "empty")], js) == "api"
    assert classify.kind_of("https://x.example/app.js", [("Sec-Fetch-Dest", "script")], js) == "script"
    assert keep_body("application/x-javascript", "https://x.example/c/f/pb/page_pc", fetched=True)
    assert not keep_body("application/x-javascript", "https://x.example/app.js")
def test_a_gzipped_json_request_body_never_crashes_the_write_check():
    import gzip

    from cyber_worker.automation.netcap import replay
    body = gzip.compress(b'{"continuation": "abc"}')
    assert replay.refused("POST", "https://example.com/v1/next", body, "application/json")  # 读不出：不重放，也不抛错
