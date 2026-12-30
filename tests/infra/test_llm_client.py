"""兼容 OpenAI 接口的模型客户端：用本机一个假服务测，不碰真的本地服务器。"""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from typing import ClassVar

import pytest

from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable, Message, record_on
from cyber_worker.infra.llm import client as client_module
from cyber_worker.infra.llm.client import OpenAICompatLLM, api_key, strip_think


class _Fake(BaseHTTPRequestHandler):
    reply = "<think>想一想</think>\n\n你好"
    status = 200
    seen: ClassVar[list] = []

    def log_message(self, *a):  # 安静
        pass

    def _send(self, code: int, body) -> None:
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._send(200, {"data": [{"id": "qwen-27b"}, {"id": "small"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((self.path, dict(self.headers), body))
        if type(self).status != 200:
            self._send(type(self).status, b'{"error": "model not found"}')
            return
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": type(self).reply}}]})


@pytest.fixture
def server():
    _Fake.seen = []
    _Fake.status = 200
    _Fake.reply = "<think>想一想</think>\n\n你好"
    srv = HTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1/"
    srv.shutdown()


def test_chat_sends_messages_and_strips_thinking(server):
    llm = OpenAICompatLLM(server, "qwen-27b", api_key="k")
    assert llm.chat([Message("system", "你是助手"), Message("user", "你好")], max_tokens=50) == "你好"
    path, headers, body = _Fake.seen[0]
    assert path == "/v1/chat/completions"
    assert headers["Authorization"] == "Bearer k"
    assert body["model"] == "qwen-27b" and body["max_tokens"] == 50
    assert body["messages"][1] == {"role": "user", "content": "你好"}
    assert "temperature" not in body and "response_format" not in body


def test_models(server):
    assert OpenAICompatLLM(server, "").models() == ["qwen-27b", "small"]


def test_service_error_is_llm_error(server):
    _Fake.status = 404
    with pytest.raises(LLMError, match="404"):
        OpenAICompatLLM(server, "nope").chat([Message("user", "hi")])


def test_no_model_configured():
    with pytest.raises(LLMError, match="model"):
        OpenAICompatLLM("http://127.0.0.1:1/v1", "").chat([Message("user", "hi")])


def test_unreachable_is_unavailable():
    with socket.socket() as s:  # 拿一个现在没人听的端口
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(LLMUnavailable, match="连不上"):
        OpenAICompatLLM(f"http://127.0.0.1:{port}/v1", "m", timeout=2).chat([Message("user", "hi")])


def test_a_machine_that_is_off_fails_fast(monkeypatch):
    """机器关着：连接一直建不起来，几秒就说连不上，不等满读超时。"""
    import http.client
    asked = []

    def hang(address, timeout=None, *a, **kw):
        asked.append(timeout)
        raise TimeoutError("timed out")

    monkeypatch.setattr(http.client.socket, "create_connection", hang)
    with pytest.raises(LLMUnavailable, match=r"连不上.*秒没连上"):
        OpenAICompatLLM("http://192.0.2.1:8080/v1", "m", timeout=60).chat([Message("user", "hi")])
    assert asked == [client_module.CONNECT_TIMEOUT]


def test_reading_keeps_the_long_timeout(server, monkeypatch):
    import http.client
    real = http.client.socket.create_connection
    socks = []

    def spy(address, timeout=None, *a, **kw):
        sock = real(address, timeout, *a, **kw)
        socks.append((timeout, sock))
        return sock

    monkeypatch.setattr(http.client.socket, "create_connection", spy)
    assert OpenAICompatLLM(server, "qwen-27b", timeout=60).chat([Message("user", "你好")]) == "你好"
    assert socks[0][0] == client_module.CONNECT_TIMEOUT
    assert socks[0][1].gettimeout() == 60


def test_a_machine_that_vanished_is_noticed_by_the_system():
    """机器断电不会通知这边：连上以后由系统隔几秒探一下，不用等满读超时。"""
    import socket
    with socket.socket() as sock:
        client_module._keep_alive(sock)
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)
        assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT) == client_module.ALIVE_TRIES
        assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL) == client_module.ALIVE_EVERY


@pytest.mark.parametrize("raw, want", [
    ("<think>a\nb</think>答案", "答案"),
    ("开头的 think 在模板里\n</think>\n答案", "答案"),
    ("<THINK></THINK> 答案 ", "答案"),
    ("没有思考", "没有思考"),
])
def test_strip_think(raw, want):
    assert strip_think(raw) == want


def test_api_key_from_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    env = tmp_path / ".env"
    assert api_key(env) is None
    env.write_text("# 注释\nOTHER=x\nLLM_API_KEY = \"sk-1\"  # 本地不用\n", encoding="utf-8")
    assert api_key(env) == "sk-1"
    env.write_text("LLM_API_KEY=\n", encoding="utf-8")
    assert api_key(env) is None
    monkeypatch.setenv("LLM_API_KEY", "from-env")
    assert api_key(env) == "from-env"


class _Streaming(BaseHTTPRequestHandler):
    chunks: ClassVar[list] = []
    gap = 0.0

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        time.sleep(getattr(type(self), "first_wait", 0.0))  # 读提示词：第一个字出来以前
        for delta in type(self).chunks:
            time.sleep(type(self).gap)
            self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode() + b"\n\n")
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")


@pytest.fixture
def streaming():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Streaming)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def test_answer_is_read_as_it_is_written(streaming):
    _Streaming.chunks, _Streaming.gap = [{"reasoning_content": "想"}, {"content": "你"}, {"content": "好"}], 0.0
    assert OpenAICompatLLM(streaming, "m").chat([Message("user", "问")], think=True) == "你好"


def test_slow_writing_is_not_a_lost_connection(streaming):
    _Streaming.chunks, _Streaming.gap = [{"reasoning_content": "想"}] * 4 + [{"content": "好"}], 0.2
    assert OpenAICompatLLM(streaming, "m", timeout=0.5).chat([Message("user", "问")], think=True) == "好"


def test_a_quick_answer_that_runs_on_is_stopped_early(streaming, monkeypatch):
    monkeypatch.setattr(client_module, "MAX_QUICK", 0.1)  # 不想的回答本该几秒写完：一直写就是在打转
    _Streaming.chunks, _Streaming.gap = [{"content": "按"}] * 8, 0.05
    with pytest.raises(LLMTooLong):
        OpenAICompatLLM(streaming, "m").chat([Message("user", "问")])
    _Streaming.chunks = [{"content": "按"}] * 8
    assert OpenAICompatLLM(streaming, "m").chat([Message("user", "问")], think=True) == "按" * 8


def test_reading_a_long_prompt_does_not_count_as_thinking_too_long(streaming, monkeypatch):
    monkeypatch.setattr(client_module, "MAX_QUICK", 0.3)  # 写回答的时限：从第一个字出来才算
    _Streaming.chunks, _Streaming.gap, _Streaming.first_wait = [{"content": "好"}] * 3, 0.01, 0.6
    try:
        assert OpenAICompatLLM(streaming, "m").chat([Message("user", "问")]) == "好好好"
    finally:
        _Streaming.first_wait = 0.0


def test_thinking_too_long_says_so(streaming, monkeypatch):
    monkeypatch.setattr(client_module, "MAX_THINK", 0.1)
    _Streaming.chunks, _Streaming.gap = [{"reasoning_content": "想"}] * 8, 0.05
    with pytest.raises(LLMTooLong, match="还没想完"):
        OpenAICompatLLM(streaming, "m").chat([Message("user", "问")], think=True)



def test_a_call_written_as_text_is_read_once_instead_of_looping(streaming):
    loop = '{"think": "发好了", "tool": "finish", "args": {"result": "好"}} </parameter> </function> </tool_call> '
    _Streaming.chunks, _Streaming.gap = [{"content": loop}] * 50, 0.0
    got = OpenAICompatLLM(streaming, "m").chat_tool([Message("user", "问")], [])
    assert got == ("finish", {"result": "好", "think": "发好了"})


def test_a_reply_stuck_repeating_is_stopped_at_once(streaming):
    for key in ("content", "reasoning_content"):  # 写在回答里、写在思考里都算
        _Streaming.chunks, _Streaming.gap = [{key: "</br>\n"}] * 400, 0.0
        began = time.monotonic()
        with pytest.raises(LLMTooLong, match="复读"):
            OpenAICompatLLM(streaming, "m").chat([Message("user", "问")], think=True)
        assert time.monotonic() - began < 5   # 不等满 MAX_THINK


def test_an_answer_dithering_inside_tool_arguments_is_stopped_with_what_was_written(streaming):
    head = "".join(f"{i}. 名字{c}：{c * 2}的来历写在这里，和别的不一样\n" for i, c in enumerate("甲乙丙丁戊己庚辛", 1))
    turns = ("9. 名字丙不行重复了，我换个\n", "9. 名字丙算了，我直接给最终版\n", "9. 名字丙不行，我直接写最终答案\n")
    body = json.dumps({"result": head + "".join(turns[i % 3] for i in range(300))}, ensure_ascii=False)
    call = [{"tool_calls": [{"index": 0, "function": {"name": "finish", "arguments": ""}}]}]
    _Streaming.chunks = call + [{"tool_calls": [{"index": 0, "function": {"arguments": body[i:i + 4]}}]}
                                for i in range(0, len(body), 4)]
    _Streaming.gap = 0.0
    with pytest.raises(LLMTooLong) as e:
        OpenAICompatLLM(streaming, "m").chat_tool([Message("user", "问")], [])
    assert e.value.looped and "名字辛" in e.value.written and len(e.value.written) < 2 * len(head)


def test_a_long_answer_is_still_recorded_with_what_was_asked(streaming):
    text = "".join(chr(0x4E00 + i) for i in range(900))
    _Streaming.chunks, _Streaming.gap = [{"content": text[i:i + 3]} for i in range(0, 900, 3)], 0.0
    sink: list = []
    with record_on(sink):
        assert OpenAICompatLLM(streaming, "m").chat([Message("user", "问")]) == text
    assert sink[0]["messages"][-1]["content"] == "问"


def test_timings_are_kept_for_the_run_log(streaming):
    _Streaming.chunks, _Streaming.gap = [{"content": "好"}], 0.0
    llm = OpenAICompatLLM(streaming, "m")
    assert llm.chat([Message("user", "问")], think=True) == "好"
    assert set(llm.stats) >= {"first", "all"}


class _Crowded(BaseHTTPRequestHandler):
    """开始回了才说装不下（llama.cpp 几个槽位共用上下文时）；前 bad 次这样，之后正常。"""
    bad, asked, words = 1, 0, "Context size has been exceeded."

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        type(self).asked += 1
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if type(self).asked <= type(self).bad:
            row = {"error": {"code": 500, "message": type(self).words, "type": "server_error"}}
        else:
            row = {"choices": [{"delta": {"content": "好"}}]}
        self.wfile.write(b"data: " + json.dumps(row).encode() + b"\n\n")


@pytest.fixture
def crowded():
    _Crowded.bad, _Crowded.asked, _Crowded.words = 1, 0, "Context size has been exceeded."
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Crowded)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_a_crowded_out_request_is_asked_again_on_its_own(crowded):
    llm = OpenAICompatLLM(crowded, "m")
    assert llm.chat([Message("user", "在吗")], think=True) == "好"
    assert _Crowded.asked == 2 and llm.stats["crowded"] and "queued" in llm.stats


def test_idle_slots_are_emptied_before_asking_on_its_own(crowded, monkeypatch):
    from cyber_worker.infra.llm import client
    freed = []
    monkeypatch.setattr(client, "free_idle", freed.append)
    OpenAICompatLLM(crowded, "m").chat([Message("user", "在吗")], think=True)
    assert freed == [crowded]                             # 只在装不下、单独再问之前腾


def test_only_idle_slots_holding_a_lot_are_emptied(monkeypatch):
    import io

    from cyber_worker.infra.llm import gate
    slots = [{"id": 0, "is_processing": False, "n_prompt_tokens": 54000},
             {"id": 1, "is_processing": True, "n_prompt_tokens": 9000},
             {"id": 2, "is_processing": False, "n_prompt_tokens": 12}]
    asked = []

    def urlopen(req, timeout=0):
        if isinstance(req, str):
            return io.BytesIO(json.dumps(slots).encode())
        asked.append(json.loads(req.data))
        return io.BytesIO(b"{}")

    monkeypatch.setattr(gate.urllib.request, "urlopen", urlopen)
    assert gate.free_idle("http://x/v1") == 54000
    assert [a["id_slot"] for a in asked] == [0] and asked[0]["cache_prompt"] is False


def test_an_error_inside_the_stream_is_an_error_not_an_empty_answer(crowded):
    from cyber_worker.engine.ports.llm import LLMOverflow
    _Crowded.bad = 99
    llm = OpenAICompatLLM(crowded, "m")
    with pytest.raises(LLMOverflow):
        llm.chat_tool([Message("user", "在吗")], [{"type": "function"}], think=True)
    assert llm.tools_ok                                   # 装不下不等于不支持工具
    _Crowded.words = "something broke"
    with pytest.raises(LLMError, match="something broke"):
        llm.chat([Message("user", "在吗")], think=True)


def test_a_step_thinks_only_so_much_unless_it_needs_depth(monkeypatch):
    """llama.cpp 上每一步限想多少；下棋这类要往深里想的、别的服务都不带这个字段。"""
    sent = []

    def fake(self, body, calls=None, limit=None):
        sent.append(body)
        calls[0] = {"name": "finish", "arguments": "{}"}
        return ""
    monkeypatch.setattr(OpenAICompatLLM, "_stream", fake)
    llm = OpenAICompatLLM("http://127.0.0.1:1/budget", "m")
    ask = [Message("user", "问")]
    llm.chat_tool(ask, [], think=True)
    client_module.gate_for(llm.base_url).set_cap(4)  # 认出是 llama.cpp
    llm.chat_tool(ask, [], think=True)
    llm.chat_tool(ask, [], think=True, deep=True)
    assert [b.get("reasoning_budget_tokens") for b in sent] == [None, client_module.THINK_TOKENS, None]
