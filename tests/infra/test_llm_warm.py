"""预热：还没开始的给真请求让路；开始读了就读完，后面的大请求接着用它读好的。"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

from cyber_worker.engine.ports.llm import Message
from cyber_worker.infra.llm import client
from cyber_worker.infra.llm.client import OpenAICompatLLM

WARM_READ = 1.2  # 假服务读预热那一大段要这么久


class _Server(BaseHTTPRequestHandler):
    log: ClassVar[list[tuple[str, float]]] = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        warm = body.get("max_tokens") == 1
        self.log.append(("预热" if warm else "聊天", time.monotonic()))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            for _ in range(int(WARM_READ / 0.1) if warm else 0):
                self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
                time.sleep(0.1)
            self.log.append(("预热好了" if warm else "聊天好了", time.monotonic()))  # 先记再发：对面收到就会来看
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"\xe5\xa5\xbd"}}]}\n\ndata: [DONE]\n\n')
        except OSError:
            self.log.append(("断开", time.monotonic()))

    def do_GET(self):  # /props：一共就装得下一个大请求
        out = json.dumps({"total_slots": 4, "default_generation_settings": {"n_ctx": 30000}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


@pytest.fixture
def llm(monkeypatch):
    monkeypatch.setattr(client, "WARM_IDLE", 0.2)
    _Server.log = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield OpenAICompatLLM(f"http://127.0.0.1:{server.server_port}/v1", "m")
    server.shutdown()


def test_a_started_warm_up_is_read_to_the_end_and_the_next_ask_waits_for_it(llm):
    """断开了服务也照样读完：打断只会让后来的白排队，读好的又被挤掉。等它读完再问，只读一遍。"""
    done = []
    t = threading.Thread(target=lambda: done.append(llm.warm([Message("system", "规矩" * 15000)], [])))
    t.start()
    while not _Server.log:
        time.sleep(0.01)
    assert llm.chat([Message("user", "在吗" * 8000)]) == "好"
    t.join(10)
    assert done == [True] and [n for n, _ in _Server.log] == ["预热", "预热好了", "聊天", "聊天好了"]


def test_a_short_ask_does_not_wait_for_the_warm_up(llm):
    t = threading.Thread(target=lambda: llm.warm([Message("system", "规矩" * 15000)], []))
    t.start()
    while not _Server.log:
        time.sleep(0.01)
    began = time.monotonic()
    assert llm.chat([Message("user", "在吗")], think=False) == "好" and time.monotonic() - began < WARM_READ / 2
    t.join(10)


def test_the_warm_up_starts_only_when_nobody_is_asking(llm):
    from cyber_worker.infra.llm.gate import gate_for
    gate, done = gate_for(llm.base_url), []
    with gate.slot(tokens=100):
        t = threading.Thread(target=lambda: done.append(llm.warm([Message("system", "规矩" * 15000)], [])))
        t.start()
        time.sleep(0.3)
        assert not _Server.log
    t.join(10)
    assert done == [True]


def test_a_waiting_warm_up_is_dropped_when_a_task_has_started(llm):
    """干活时两步之间没在问模型，不是空闲：让了路的预热不能趁这个空当插回来。"""
    from cyber_worker.infra.llm.gate import gate_for
    gate, done, busy = gate_for(llm.base_url), [], threading.Event()
    with gate.slot(tokens=100):
        t = threading.Thread(target=lambda: done.append(
            llm.warm([Message("system", "规矩" * 15000)], [], lambda: not busy.is_set())))
        t.start()
        time.sleep(0.2)
        busy.set()
        llm.chat([Message("user", "在吗")], think=False)
    t.join(10)
    assert done == [False] and "预热" not in [n for n, _ in _Server.log]
