"""POST 翻页的请求重放：翻页字段在请求正文里（JSON / 表单 / GraphQL），只重放查数据的请求。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

from cyber_worker.automation.netcap import paging, replay
from cyber_worker.automation.netcap.service import CaptureService
from cyber_worker.infra.sqlite.netcap_store import SqliteExchangeStore

JSON_TYPE = [("Content-Type", "application/json"), ("Cookie", "sid=1")]


def _page(cursor: int, end: int = 60) -> bytes:
    return json.dumps({"data": {"has_more": cursor + 20 < end, "next_cursor": str(cursor + 20),
                                "comments": [{"id": cursor + i, "user": {"nickname": f"用户{cursor + i}"},
                                              "text": f"第 {cursor + i} 条评论，说点什么",
                                              "create_time": 1797000000} for i in range(20)]}}).encode()


class _Api(BaseHTTPRequestHandler):
    seen: ClassVar[list[tuple[str, dict]]] = []

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        got = json.loads(self.rfile.read(size))
        type(self).seen.append((self.path, got))
        cursor = int((got.get("variables") or got).get("cursor") or 0)
        body = _page(cursor)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def api():
    _Api.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def _first(svc, store, url, body, headers=JSON_TYPE):
    ex = replay.send("POST", url, headers, body)
    ex.id = "a" * 16
    store.put(svc.captured(ex))
    return ex.id


def test_post_json_cursor_pages(tmp_path, api):
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    ex_id = _first(svc, store, f"{api}/api/comment/list",
                   json.dumps({"item_id": "7", "cursor": 0, "count": 20}).encode())
    items, pages, why = svc.fetch_more(ex_id, pages=5, limit=100, pause=0)
    assert pages == 2 and len(items) == 40 and items[0]["who"] == "用户20" and "到头" in why
    sent = [b for _, b in _Api.seen[1:]]
    assert sent == [{"item_id": "7", "cursor": 20, "count": 20}, {"item_id": "7", "cursor": 40, "count": 20}]


def test_graphql_query_variables_page(tmp_path, api):
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    body = {"operationName": "CommentsQuery", "query": "query CommentsQuery($cursor: String) { comments }",
            "variables": {"postId": "p1", "cursor": "0"}}
    ex_id = _first(svc, store, f"{api}/graphql", json.dumps(body).encode())
    items, pages, _ = svc.fetch_more(ex_id, pages=1, limit=100, pause=0)
    assert pages == 1 and len(items) == 20
    assert _Api.seen[-1][1]["variables"] == {"postId": "p1", "cursor": "20"}  # 原来是字符串，照样写字符串


def test_form_body_page_number():
    p = paging.of("https://x.invalid/api/list", json.dumps({"total": 100}).encode(), 20,
                  b"oid=1&pn=2&ps=20", "application/x-www-form-urlencoded")
    assert p is not None and p.where == paging.FORM and p.next_value == "3" and p.more
    url, body = paging.next_request("https://x.invalid/api/list", b"oid=1&pn=2&ps=20", p)
    assert url == "https://x.invalid/api/list" and body == b"oid=1&pn=3&ps=20"


@pytest.mark.parametrize(("url", "body", "said"), [
    ("https://x.invalid/graphql", {"query": "mutation AddComment { addComment(text: \"hi\") }"}, "mutation"),
    ("https://x.invalid/graphql", {"operationName": "CreateTweet", "variables": {}}, "CreateTweet"),
    ("https://x.invalid/api/comment/add", {"cursor": 0}, "add"),
    ("https://x.invalid/api/comment/list", {"cursor": 0, "content": "你好呀"}, "content"),
])
def test_writes_are_not_replayed(url, body, said):
    why = replay.refused("POST", url, json.dumps(body).encode(), "application/json")
    assert said in why


def test_reads_are_replayed():
    assert replay.refused("GET", "https://x.invalid/a?pn=1", b"", "") == ""
    assert replay.refused("POST", "https://x.invalid/api/comment/list",
                          b'{"cursor": 0, "keyword": "cat"}', "application/json") == ""
    assert replay.refused("DELETE", "https://x.invalid/api/comment/1", b"", "")


def test_refused_post_is_not_sent(tmp_path, api):
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    ex_id = _first(svc, store, f"{api}/api/comment/publish", json.dumps({"cursor": 0}).encode())
    before = len(_Api.seen)
    items, pages, why = svc.fetch_more(ex_id, pages=3, limit=100, pause=0)
    assert not items and pages == 0 and "不重放" in why and len(_Api.seen) == before


def test_signed_requests_are_tried_directly_first(tmp_path, api):
    """很多网站带签名参数却不校验：网站认就直接要，不用开后台网页。"""
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    ex_id = _first(svc, store, f"{api}/api/comment/list?a_bogus=xyz", json.dumps({"cursor": 0}).encode(),
                   [*JSON_TYPE, ("X-s", "XYW_abc"), ("Referer", "https://www.example.com/note/1")])
    asked = []
    svc.page_scroller = lambda page, pages, enough, stop: asked.append(page) or "滚到底了"
    items, pages, _ = svc.fetch_more(ex_id, pages=2, limit=100, pause=0)
    assert not asked and pages == 2 and len(items) == 40


def test_cursor_echoed_under_the_same_name():
    p = paging.of("https://x.invalid/api/comment/list", json.dumps({"cursor": "54", "has_more": True}).encode(), 20,
                  b'{"item_id": "1", "cursor": "3", "limit": 20}', "application/json")
    assert p is not None and p.param == "cursor" and p.next_value == "54" and p.where == paging.JSON


def test_later_pages_ask_for_more_rows_when_paging_by_cursor():
    p = paging.of("https://x.invalid/api/comment/list", json.dumps({"cursor": "3", "has_more": True}).encode(), 3,
                  b'{"item_id": "1", "cursor": "0", "limit": 3}', "application/json")
    _url, body = paging.bigger_pages("https://x.invalid/api/comment/list", b'{"item_id": "1", "cursor": "0", "limit": 3}',
                                    "application/json", p)
    assert json.loads(body)["limit"] == 20
    by_page = paging.of("https://x.invalid/list?pn=1&ps=5", json.dumps({"total": 100}).encode(), 5)
    assert paging.bigger_pages("https://x.invalid/list?pn=1&ps=5", b"", "", by_page)[0].endswith("ps=5")
