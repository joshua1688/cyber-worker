"""兼容 OpenAI 接口的大模型客户端：用本机一个假服务测，不碰真的本地服务器。"""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from typing import ClassVar

import pytest

from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable, Message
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
