"""读列表时接口优先：屏上读到的几条对上抓包里的某个接口，就整张从接口拿、照接口翻页，不再一屏屏滚。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from live_fakes import D, FakeDriver, agent_runner, wait_end

from cyber_worker.automation.agent.tools import api_list
from cyber_worker.automation.netcap import replay
from cyber_worker.automation.netcap.service import CaptureService
from cyber_worker.infra.sqlite.netcap_store import SqliteExchangeStore

PAGE = "https://www.example.com/p/1"
TOTAL = 60


def _comment(n: int) -> dict:
    return {"comment_id": f"c{n}", "user_info": {"user_name": f"用户{n}"},
            "comment_info": {"comment_content": f"{n}号说：这个说得很有道理啊", "ctime": 1797000000 - n * 3600}}


class _Api(BaseHTTPRequestHandler):
    def do_POST(self):
        got = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        n = int(got.get("cursor") or 0)
        body = json.dumps({"data": [_comment(i) for i in range(n, min(n + 20, TOTAL))], "cursor": str(n + 20),
                           "count": TOTAL, "has_more": n + 20 < TOTAL}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def netcap(tmp_path, monkeypatch):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    svc.proxy = object()  # 只当「开着」用：这里不起代理，页面加载时的请求直接存进去
    monkeypatch.setattr(api_list, "wall_start", lambda run: 0.0)
    first = replay.send("POST", f"http://127.0.0.1:{httpd.server_port}/api/comment/list",
                        [("Content-Type", "application/json"), ("Referer", PAGE)], b'{"item": "1", "cursor": 0}')
    store.put(svc.captured(first))
    yield svc
    svc.proxy = None
    httpd.shutdown()


def _screen(n: int = 4) -> list[tuple[str, str]]:
    return [(f"e{i}", f"用户{i} | {i}号说：这个说得很有道理啊 | 2 天前") for i in range(n)]


def test_read_all_takes_the_whole_list_from_the_api(netcap):
    driver = FakeDriver(page=_screen())
    driver.page_url = lambda: PAGE
    driver.scroll = lambda *a, **k: driver.calls.append(("scroll",))
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="社区", inputs={}), D("read_all", limit=50),
                                   D("finish", result="好")], driver)
    r.netcap = netcap
    r._login_note = lambda *a: "要登录才能看更多"
    r.start("把评论读 50 条")
    wait_end(r)
    told = next(x for x in asked[-1]["done"] if "接口" in x)
    assert "从网站接口直接拿到 50 条" in told and "4 条和接口对上了" in told
    assert len(r._run.feed) == 50 and r._run.feed[49]["who"] == "用户49"
    assert "要登录" not in told  # 要的条数拿够了：别的请求被拒也不用问登录
    assert driver.calls.count(("scroll",)) <= 1  # 认出来就不再一屏屏滚


def test_reading_everything_follows_the_api_to_its_end(netcap):
    api = api_list.find(netcap, PAGE, 0.0, [{"who": f"用户{i}", "text": f"{i}号说：这个说得很有道理啊"}
                                             for i in range(3)])
    assert api is not None and api.matched == 3
    assert api_list.complete(netcap, api, None, stop=lambda: False)
    assert len(api.items) == TOTAL and not api.more
    feed = api_list.to_feed(api.items)
    assert feed[0]["who"] == "用户0" and feed[0]["time"] and feed[0]["api"]


def test_no_match_or_unknown_paging_keeps_scrolling(netcap):
    assert api_list.find(netcap, PAGE, 0.0, [{"who": "甲", "text": "完全不一样的一条评论内容"},
                                             {"who": "乙", "text": "另外一条也对不上的评论"}]) is None
    api = api_list.find(netcap, PAGE, 0.0, [{"who": f"用户{i}", "text": f"{i}号说：这个说得很有道理啊"}
                                             for i in range(3)])
    assert api is not None
    netcap.paging_of = lambda row: None  # 看不出翻页：不知道是不是全部
    assert not api_list.complete(netcap, api, 50, stop=lambda: False)


def test_a_list_not_yet_on_screen_is_taken_by_what_the_user_asked_for(netcap):
    assert api_list.wanted_kind("评论", "把这篇文章的评论读 80 条") == "comment"
    driver = FakeDriver(page=[("e1", "文章正文第一段，讲了很多事情"), ("e2", "文章正文第二段，接着讲")])
    driver.page_url = lambda: PAGE
    driver.scroll = lambda *a, **k: driver.calls.append(("scroll",))
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="社区", inputs={}), D("read_all", target="评论"),
                                   D("finish", result="好")], driver)
    r.netcap = netcap
    r.start("把这篇文章的评论都读给我")
    wait_end(r)
    told = next(x for x in asked[-1]["done"] if "接口" in x)
    assert f"从网站接口直接拿到 {TOTAL} 条" in told and "还没滚到" in told


def test_opening_a_page_says_what_its_api_already_has(netcap):
    note = api_list.summary(netcap, PAGE, 0.0, wait=0, kind="comment")
    assert api_list.summary(netcap, PAGE, 0.0, wait=0, kind="product") == ""  # 只说用户要的那种
    assert "评论 20 条" in note and f"一共 {TOTAL} 条" in note and "read_all" in note
    assert api_list.summary(netcap, "https://other.example.org/a", 0.0, wait=0) == ""


def test_a_login_reason_needs_something_that_said_login():
    from cyber_worker.automation.agent.guards.finish import unfounded_login
    assert unfounded_login("一共 118 条，不登录只能看到这些，剩下的要登录才能看。", ["读到 80 条"])
    assert not unfounded_login("剩下的要登录才能看。", ["读的时候发现要登录才能看更多"])
    assert not unfounded_login("读到 80 条评论。", [])
    assert unfounded_login("不登录只能看到这 20 条。", ["首页 | 登录 | 注册", "删除 | 赞 (21) 回复"])  # 登录按钮不算
    assert not unfounded_login("剩下的要登录才能看。", ["登录后查看更多回复"])


class _Threads(BaseHTTPRequestHandler):
    """一楼只先给一条回复，其余在回复接口里（照 comment_id 要）。"""

    def do_POST(self):
        got = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        if self.path.startswith("/api/reply"):
            up = got["comment_id"]
            data = [{"reply_id": f"{up}-r{i}", "reply_info": {"reply_content": f"{up} 的第{i}个回复内容",
                     "reply_comment_id": up}, "user_info": {"user_name": f"回复人{i}"}} for i in range(3)]
            out = {"data": data, "cursor": "3", "has_more": False}
        else:
            out = {"data": [{"comment_id": f"c{n}", "user_info": {"user_name": f"楼主{n}"},
                             "comment_info": {"comment_content": f"{n}号楼说：这事得好好想想", "reply_count": 3},
                             "reply_infos": [{"reply_id": f"c{n}-r0", "reply_info": {"reply_content": f"c{n} 的第0个回复内容",
                                              "reply_comment_id": f"c{n}"}, "user_info": {"user_name": "回复人0"}}]}
                            for n in range(4)], "cursor": "4", "has_more": False}
        body = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_folded_replies_are_fetched_through_the_reply_api(tmp_path, monkeypatch):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Threads)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    svc.proxy = object()
    monkeypatch.setattr(api_list, "THREAD_PAUSE", 0)
    base = f"http://127.0.0.1:{httpd.server_port}"
    head = [("Content-Type", "application/json"), ("Referer", PAGE)]
    for url, body in ((f"{base}/api/comment/list", b'{"item": "1", "cursor": 0}'),
                      (f"{base}/api/reply/list", b'{"comment_id": "c0", "cursor": "0"}')):
        store.put(svc.captured(replay.send("POST", url, head, body)))
    try:
        api = api_list.find(svc, PAGE, 0.0, [{"who": f"楼主{i}", "text": f"{i}号楼说：这事得好好想想"} for i in range(3)])
        assert api is not None and api_list.complete(svc, api, None)
        assert api_list.threads(svc, api, PAGE, 0.0, cap=20) >= 3
        feed = api_list.to_feed(api.items)
        tops = [i for i, f in enumerate(feed) if f.get("parent") is None]
        assert len(tops) == 4 and len(feed) == 16  # 4 楼 × (1 + 3 条回复)
        assert all(feed[i]["parent"] == tops[1] for i in range(tops[1] + 1, tops[2]))
    finally:
        svc.proxy = None
        httpd.shutdown()


def test_reading_a_time_span_stops_at_the_first_older_one(netcap):
    api = api_list.find(netcap, PAGE, 0.0, [{"who": f"用户{i}", "text": f"{i}号说：这个说得很有道理啊"} for i in range(3)])
    assert api is not None
    cutoff = 1797000000 - 30 * 3600 - 1  # 一小时一条：0…30 号在这段时间里
    assert api_list.complete(netcap, api, None, cutoff=cutoff)
    assert len(api.items) == 31 and api.bounded and api.fetched == 1  # 翻到第 2 页（20–39）就够了，不要第 3 页
    assert "这段时间的都在这" in api_list.report(api, None)


def test_items_without_times_cannot_be_read_by_time():
    assert api_list.not_before([{"id": "a", "text": "x"}, {"id": "b", "text": "y"}], 0.0) is None


def test_pictures_in_the_api_are_saved_onto_their_entries(tmp_path):
    from cyber_worker.automation.agent.tools import api_pics
    items = [{"id": "a", "text": "有图", "images": ["https://img.invalid/1.jpg", "https://img.invalid/2.jpg"]},
             {"id": "b", "text": "没图", "avatar": "https://img.invalid/face.jpg"},
             {"id": "c", "text": "坏图", "image": "https://img.invalid/broken.jpg"}]
    feed = api_list.to_feed(items)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    n = api_pics.attach(feed, items, tmp_path, PAGE,
                        fetch=lambda url, ref: None if "broken" in url else (png + url.encode(), ".png", (100, 100)))
    assert n == 2 and len(feed[0]["pics"]) == 2 and feed[1]["pics"] == [] and feed[2]["pics"] == []
    assert all((tmp_path / rel).exists() for rel in feed[0]["pics"])


def test_a_total_the_api_stated_is_not_a_made_up_number():
    from types import SimpleNamespace

    from cyber_worker.automation.agent.guards.finish import before_finish
    from cyber_worker.engine.cite import Sources
    done = ["滚动读全部（一共读到 165 段）",
            "从网站接口直接拿到 80 条（接口说一共 118 条；拿够了 80 条就停了）"]
    task = SimpleNamespace(done=done, steers=[], viewed=[], building=False, ready=True, acted=True, rec=None,
                           driver=None, worked=lambda _r: 0, ignored_pick=lambda n: None, first=lambda k: True, returned="")
    run = SimpleNamespace(steps=[], talk=[], task=True, asks=[], feed=[{}], cards=[{}], found=None, text="读评论",
                          sources=Sources())
    rt = SimpleNamespace(_history=[], _video_facts=lambda: [], keep_display=False)
    c = SimpleNamespace(run=run, task=task, seen=[], args={})
    assert before_finish(rt, c, "", "文章一共 118 条评论，这是前 80 条。") is None


def test_two_versions_of_one_list_count_as_one(netcap):
    first = netcap.since(0.0, "")[0]
    twin = replay.send("POST", first.url.replace("/api/comment/list", "/api/v2/comment/list"),
                       [("Content-Type", "application/json"), ("Referer", PAGE)], b'{"item": "1", "cursor": 0}')
    netcap.store.put(netcap.captured(twin))
    api = api_list.by_kind(netcap, PAGE, 0.0, "comment")
    assert api is not None and len(api.items) == 20
    assert api_list.summary(netcap, PAGE, 0.0, wait=0, kind="comment").count("评论 20 条") == 1


def test_replies_written_in_the_page_html_are_taken_too(tmp_path):
    from cyber_worker.automation.netcap.model import Exchange
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    svc.proxy = object()
    cells = "".join(f'<div class="cell" id="r_{i}"><strong><a href="/member/u{i}" class="dark">u{i}</a></strong>'
                    f'<span class="ago" title="2026-12-14 09:0{i % 10}:00 +08:00">1 小时前</span>'
                    f'<div class="reply_content">第{i}楼的回复内容写得比较长一点</div></div>' for i in range(30))
    html = f'<html><body><div id="Main"><div class="box">{cells}</div></div></body></html>'.encode()
    ex = Exchange(id="d1", started=1.0, method="GET", url="https://www.v2ex.invalid/t/1", status=200,
                  req_headers=[("Sec-Fetch-Dest", "document")],
                  resp_headers=[("Content-Type", "text/html; charset=utf-8")], resp_body=html, resp_size=len(html))
    store.put(svc.captured(ex))
    try:
        screen = [{"who": f"u{i}", "text": f"第{i}楼的回复内容写得比较长一点"} for i in range(3)]
        api = api_list.find(svc, "https://www.v2ex.invalid/t/1", 0.0, screen)
        assert api is not None and api_list.complete(svc, api, 20)
        api.feed = api_list.to_feed(api.items)[:20]
        assert api.feed[0]["who"] == "u0" and "网页源码里" in api_list.report(api, 20)
    finally:
        svc.proxy = None


class _Videos(BaseHTTPRequestHandler):
    """两个视频走同一个评论接口，只有视频编号不同；按热度、按时间也是同一个接口。"""

    def do_GET(self):
        import urllib.parse
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        n, name = int(q.get("cursor") or 0), q["oid"] + q.get("mode", "")
        body = json.dumps({"data": [{"comment_id": f"{name}-{i}", "user_info": {"user_name": f"{name}的观众{i}"},
                                     "comment_info": {"comment_content": f"{name} 的第 {i} 条评论，说得真好"}}
                                    for i in range(n, min(n + 20, 40))],
                           "cursor": str(n + 20), "count": 40, "has_more": n + 20 < 40}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_comments_of_the_last_video_do_not_lead_the_next_ones_list(tmp_path):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Videos)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    store = SqliteExchangeStore(tmp_path)
    svc = CaptureService(tmp_path, store)
    svc.proxy = object()
    base = f"http://127.0.0.1:{httpd.server_port}/api/comment/list"
    first, second = "https://www.example.com/video/A", "https://www.example.com/video/B"
    for q, page in (("oid=A&cursor=0", first), ("oid=A&cursor=20", first), ("oid=B&cursor=0", second),
                    ("oid=B&mode=2&cursor=0", second)):
        store.put(svc.captured(replay.send("GET", f"{base}?{q}", [("Referer", page)], b"")))
    try:
        seen = [{"who": f"B的观众{i}", "text": f"B 的第 {i} 条评论，说得真好"} for i in range(3)]
        api = api_list.find(svc, second, 0.0, seen)
        assert api is not None and {it["who"][0] for it in api.items} == {"B"} and len(api.items) == 20
        assert api.items[0]["who"] == "B的观众0"  # 换了排序的那张也不混进来
        old = api_list.find(svc, first, 0.0, [{"who": f"A的观众{i}", "text": f"A 的第 {i} 条评论，说得真好"} for i in (1, 22, 5)])
        assert old is not None and len(old.items) == 40  # 同一张列表的两页还是接在一起
        only = api_list.by_kind(svc, first, 0.0, "comment")  # 还没滚到评论区：只认这个网页要来的
        assert only is not None and only.items[0]["who"] == "A的观众0"
    finally:
        svc.proxy = None
        httpd.shutdown()


def test_two_threads_written_in_html_are_two_lists():
    from cyber_worker.automation.netcap import paging
    assert paging.position("https://a.example/item?id=1") == {}
    assert paging.position("https://a.example/list?oid=3&pn=2&sort=hot") == {"pn": "2"}
    assert api_list._page_key("https://a.example/item?id=1") != api_list._page_key("https://a.example/item?id=2")
    assert api_list._page_key("https://a.example/v/1/?vd_source=x") == api_list._page_key("https://a.example/v/1")
