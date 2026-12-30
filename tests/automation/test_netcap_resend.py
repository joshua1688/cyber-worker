"""重放一条请求：什么都能发、只发一次，换新凭证、改字段、起名存下来、把响应交给模型。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from cyber_worker.automation.agent.tools.network import NetworkTools
from cyber_worker.automation.netcap import replay
from cyber_worker.automation.netcap.resend import Draft, Edit, edit, refresh
from cyber_worker.automation.netcap.service import CaptureService
from cyber_worker.engine.planner import Situation
from cyber_worker.engine.planner.checks import RULES
from cyber_worker.engine.planner.situation import Rejected
from cyber_worker.infra.sqlite.netcap_store import SqliteExchangeStore

ID = "a" * 16


@pytest.fixture
def site():
    """领奖励的接口：第一次领到，再领说领过了；/hang 收下就断开。"""
    got: list[tuple[str, str, str, bytes]] = []

    class Api(BaseHTTPRequestHandler):
        def _any(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            got.append((self.command, self.path, self.headers.get("Cookie") or "", body))
            if self.path == "/hang":
                self.close_connection = True
                return
            claimed = sum(p == "/reward/claim" for _, p, _, _ in got) > 1
            out = {"code": 1001, "message": "今天已经领过了"} if claimed else \
                {"code": 0, "message": "领取成功", "data": {"coin": 5}}
            raw = json.dumps(out, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_DELETE = do_PUT = _any

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{httpd.server_port}", got=got)
    httpd.shutdown()


def captured(tmp_path, method, url, body=b"", cookie="sid=old-session-1; csrf=old-token-123", id_=ID, started=1000.0):
    svc = CaptureService(tmp_path, SqliteExchangeStore(tmp_path))
    ex = replay.Exchange(id=id_, started=started, ended=started, method=method, url=url, status=200, req_body=body,
                         req_size=len(body), req_headers=[("Cookie", cookie), ("Content-Type", "application/json")])
    svc.store.put(svc.captured(ex))
    return svc


def tool(svc, **args):
    t = NetworkTools()
    t.netcap, t._begin = svc, lambda *_a, **_k: None
    args = RULES["net_replay"]("net_replay", args, Situation(task="重放"))
    return t._net_replay(None, SimpleNamespace(args=args, think=""))


@pytest.mark.parametrize("method,path", [("POST", "/reward/claim"), ("POST", "/post/like"), ("DELETE", "/item/1"), ("PUT", "/x")])
def test_any_request_is_sent_exactly_once(tmp_path, site, method, path):
    svc = captured(tmp_path, method, site.url + path, b'{"content":"hi","id":7}')
    got = svc.resend(ID, Edit())
    assert got.sent.exchange.status == 200
    assert [(m, p, b) for m, p, _, b in site.got] == [(method, path, b'{"content":"hi","id":7}')]
    assert svc.store.detail(got.sent.exchange.id)["method"] == method  # 也记进抓包记录


def test_the_model_reads_what_the_site_said(tmp_path, site):
    svc = captured(tmp_path, "POST", site.url + "/reward/claim", b"{}")
    first, again = tool(svc, id=ID), tool(svc, id=ID)
    assert "HTTP 状态 200" in first and "领取成功" in first and '"coin": 5' in first
    assert "HTTP 状态 200" in again and "今天已经领过了" in again and "业务码 1001" in again


def test_no_reply_is_not_called_unsent_and_not_retried(tmp_path, site):
    svc = captured(tmp_path, "POST", site.url + "/hang", b"{}")
    said = tool(svc, id=ID)
    assert replay.NO_REPLY in said and "别直接再发一次" in said
    assert len(site.got) == 1


def test_credentials_come_from_the_latest_request(tmp_path, site):
    svc = captured(tmp_path, "POST", site.url + "/reward/claim", b'{"csrf":"old-token-123"}')
    captured(tmp_path, "GET", site.url + "/home", cookie="sid=new-session-2; csrf=new-token-456", id_="b" * 16, started=2000.0)
    assert svc.resend(ID, Edit()).renewed == ["cookie"]
    _, _, cookie, body = site.got[-1]
    assert cookie == "sid=new-session-2; csrf=new-token-456" and body == b'{"csrf":"new-token-456"}'


def test_refresh_leaves_binary_body_alone():
    d = Draft("POST", "https://a.com/x", [("Cookie", "t=abcdefgh1")], b"\xff\x00abcdefgh1")
    got, _ = refresh(d, [[("Cookie", "t=zzzzzzzz2")]])
    assert got.body == d.body and got.headers == [("Cookie", "t=zzzzzzzz2")]


def test_edit_fields_wherever_they_are():
    d = Draft("POST", "https://a.com/x?page=1&k=v", [("Content-Type", "application/json"), ("X-A", "1")],
              b'{"data":{"count":1},"name":"a"}')
    got, missing = edit(d, Edit(fields={"page": 3, "data.count": "2", "name": "b", "nope": 1}, headers={"X-A": "", "X-B": "2"}))
    assert missing == ["nope"] and got.url == "https://a.com/x?page=3&k=v"
    assert json.loads(got.body) == {"data": {"count": 2}, "name": "b"}
    assert got.headers == [("Content-Type", "application/json"), ("X-B", "2")]
    form = Draft("POST", "https://a.com/x", [("Content-Type", "application/x-www-form-urlencoded")], b"a=1&b=2")
    assert edit(form, Edit(fields={"b": 5}))[0].body == b"a=1&b=5"


def test_saved_request_outlives_the_capture_log(tmp_path, site):
    svc = captured(tmp_path, "POST", site.url + "/reward/claim", b'{"id":7}')
    assert "这次没发" in tool(svc, id=ID, save_as="领签到奖励", send=False) and not site.got
    svc.store.clear()
    assert "领取成功" in tool(svc, name="领签到奖励")
    assert site.got[0][3] == b'{"id":7}'
    assert (tmp_path / "saved_requests.json").stat().st_mode & 0o777 == 0o600
    assert "领签到奖励" in tool(svc, name="没有这个")  # 名字不对就说有哪些


def test_one_time_edit_does_not_change_the_saved_one(tmp_path, site):
    svc = captured(tmp_path, "POST", site.url + "/x", b'{"id":7}')
    svc.resend(ID, Edit(), send=False, save_as="甲")
    captured(tmp_path, "GET", site.url + "/home", cookie="sid=new-session-2", id_="b" * 16, started=9e9)
    svc.resend("甲", Edit(fields={"id": 8}))
    d, body = svc.saved.get("甲")
    assert body == b'{"id":7}' and "new-session-2" in dict(d["req_headers"])["Cookie"]


def test_rule_only_checks_the_form():
    s = Situation(task="重放")
    with pytest.raises(Rejected):
        RULES["net_replay"]("net_replay", {}, s)
    with pytest.raises(Rejected):
        RULES["net_replay"]("net_replay", {"id": ID, "send": False}, s)
    assert RULES["net_replay"]("net_replay", {"id": ID, "body": {"a": 1}}, s)["body"] == '{"a": 1}'


@pytest.mark.parametrize("pointer,want", [("touch", "phone"), ("mouse", "web")])
def test_click_capture_only_lists_the_window_that_was_clicked(tmp_path, pointer, want):
    svc = CaptureService(tmp_path, SqliteExchangeStore(tmp_path))
    svc.proxy = SimpleNamespace(port=1)

    def click(*_a, **_k):
        now = replay.time.time()
        for i, (client, path) in enumerate((("device", "phone"), ("", "web"))):
            ex = replay.Exchange(id=str(i) * 16, started=now, ended=now, method="POST", url=f"https://a.com/{path}", status=200)
            ex.client = client
            svc.store.put(svc.captured(ex))
    t = NetworkTools()
    t.netcap, t._act = svc, click
    from cyber_worker.engine.planner import Decision
    st = SimpleNamespace(driver=None, screen=(), variables={}, rec=None, building=False)
    c = SimpleNamespace(driver=SimpleNamespace(pointer_type=lambda: pointer), d=Decision("", "click_capture", {"target": "e1"}),
                        args={"target": "e1", "wait": 1}, task=st, run=None, done=[], seen={})
    said = t._click_capture(c)
    assert f"a.com/{want}" in said and "来了 1 个请求" in said
