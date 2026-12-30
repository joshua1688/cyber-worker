import pytest


def test_a_complete_answer_followed_by_repetition_is_kept():
    from cyber_worker.engine.llm import parse_json
    from cyber_worker.infra.llm.client import _answered_then_more
    one = '{"think": "往左推 6", "tool": "click", "args": {"ref": "e3"}}'
    assert parse_json(one + "\n}\n}\n}") == {"think": "往左推 6", "tool": "click", "args": {"ref": "e3"}}
    assert parse_json(one + "\n" + one)["tool"] == "click"  # 复读了一遍
    assert _answered_then_more(one + "\n}")  # 写完还在写：可以收手了
    assert not _answered_then_more(one)  # 刚写完：等它自己结束
    assert not _answered_then_more('{"think": "写到一半 }', )  # 引号里的 } 不算
    assert not _answered_then_more("<think>{\"a\": 1} 想想</think>")  # 还没想完


def test_stream_timings_are_read_from_llama_cpp_and_openai_usage():
    from cyber_worker.infra.llm.client import _timings
    llama = b'{"choices":[],"timings":{"prompt_n":812,"cache_n":24000,"prompt_ms":1503.2,"predicted_n":40}}'
    assert _timings(llama) == {"prompt": 812, "cached": 24000, "prompt_ms": 1503, "out": 40}
    openai = b'{"choices":[],"usage":{"prompt_tokens":900,"completion_tokens":12,"prompt_tokens_details":{"cached_tokens":800}}}'
    assert _timings(openai) == {"prompt": 900, "cached": 800, "out": 12}
    assert _timings(b"not json") == {}


def test_a_reply_stuck_repeating_one_bit_is_spotted():
    from cyber_worker.infra.llm.client import looping
    assert looping("好的，" + "</br>\n" * 100)                      # 卡在复读：马上停，不等满时限
    assert looping("想一想" + "}" * 500)
    assert not looping("</br>\n" * 10)                              # 还短：不下结论
    normal = "".join(f"第 {i} 段：周末去徒步，带水和面包。\n" for i in range(40))
    assert not looping(normal)                                      # 正常的长回答
    assert not looping(" " * 500)                                   # 空白不算


@pytest.mark.parametrize("headers_first", [True, False])  # 看图时响应头也要等很久才来
def test_a_request_is_hung_up_as_soon_as_it_is_cancelled(headers_first):
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from cyber_worker.engine.ports.llm import LLMCancelled, Message, cancel_on
    from cyber_worker.infra.llm.client import OpenAICompatLLM

    class Slow(BaseHTTPRequestHandler):  # 像 llama.cpp：响应头马上回，读提示词读了很久，一个字都还没出来
        def do_POST(self):
            if not headers_first:
                time.sleep(5)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.flush()
            time.sleep(5)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        llm = OpenAICompatLLM(f"http://127.0.0.1:{server.server_port}/v1", "m", timeout=30)
        stop = threading.Event()
        threading.Timer(0.3, stop.set).start()
        began = time.monotonic()
        with cancel_on(stop), pytest.raises(LLMCancelled):
            llm.chat([Message("user", "你好")])
        assert time.monotonic() - began < 1.5  # 不等那 5 秒
    finally:
        server.shutdown()


def test_the_token_meter_reports_reading_then_speed():
    from cyber_worker.engine.ports.llm import meter_on
    from cyber_worker.infra.llm.client import Meter
    got = []
    with meter_on(lambda state, tps: got.append((state, tps))):
        from cyber_worker.engine.ports.llm import token_meter
        m = Meter(token_meter())
    assert got == [("read", None)]
    m.n, m.first = 10, m.first or 0.0                       # 出了 10 段
    import time
    m.first = time.monotonic() - 2
    m.done(out=60)                                          # 服务说出了 60 个词元、用了 2 秒
    assert got[-1][0] == "idle" and 29 <= got[-1][1] <= 31
    assert Meter(None).report is None                       # 没挂回调：什么都不做


def test_prefill_speed_comes_from_progress_or_the_finished_request():
    from cyber_worker.infra.llm.client import Meter, _progress_speed, prefill_speed
    assert _progress_speed(b'{"prompt_progress": {"total": 4422, "cache": 0, "processed": 2048, "time_ms": 1600}}') == 1280.0
    assert _progress_speed(b'{"prompt_progress": {"total": 9000, "cache": 8000, "processed": 8010, "time_ms": 900}}') is None
    assert prefill_speed({"prompt": 4422, "cached": 0, "prompt_ms": 3605}) == 1226.6         # llama.cpp：读用了多久
    assert prefill_speed({"prompt": 3000, "cached": 1000, "first": 2.0}) == 1000.0           # 别的服务：等第一段的时间
    assert prefill_speed({"prompt": 40, "first": 0.1}) is None                               # 太少：不算
    got = []
    m = Meter(lambda state, tps: got.append((state, tps)), guess=900.0)                      # 上一次实测的先顶着
    m.prefill(1280.0)
    m.done(out=None, pre=1226.6)
    assert got[:3] == [("read", 900.0), ("read", 1280.0), ("pre", 1226.6)]


def test_the_card_keeps_both_speeds_and_lights_the_one_in_progress():
    from cyber_worker.automation.live import LiveRunner, Run
    r, run = LiveRunner(None), Run("r1", "x")
    r._speed(run, "read", None)
    assert run.speed == {"state": "read"}                                                    # 还没有数
    r._speed(run, "read", 1200.0)
    r._speed(run, "out", 41.0)
    r._speed(run, "pre", 1300.0)
    r._speed(run, "idle", 38.0)
    assert run.speed == {"state": "idle", "pre": 1300.0, "tps": 38.0}
    r._speed(run, "read", None)                                                              # 下一步在读：两个数都留着
    assert run.speed == {"state": "read", "pre": 1300.0, "tps": 38.0}


def test_a_model_gets_its_family_icon():
    from cyber_worker.infra.llm.providers import icon_of
    assert icon_of("Qwen3.8", "llamacpp") == "qwen"
    assert icon_of("deepseek-chat", "deepseek") == "deepseek"
    assert icon_of("my-own-model", "ollama") == "ollama"
    assert icon_of("my-own-model", "custom") == ""


def _serve(handler):
    import threading
    from http.server import ThreadingHTTPServer
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_progress_that_never_moves_counts_as_a_dead_server():
    """一直报读提示的进度、进度却不动：不能一直等下去，按断线算。"""
    import time
    from http.server import BaseHTTPRequestHandler

    import pytest

    from cyber_worker.engine.ports.llm import LLMBusy, Message
    from cyber_worker.infra.llm.client import OpenAICompatLLM

    class Stuck(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for _ in range(40):
                self.wfile.write(b'data: {"prompt_progress": {"total": 9000, "processed": 512, "time_ms": 100}}\n\n')
                self.wfile.flush()
                time.sleep(0.1)

        def log_message(self, *a):
            pass

    server = _serve(Stuck)
    try:
        llm = OpenAICompatLLM(f"http://127.0.0.1:{server.server_port}/v1", "m", timeout=0.5)
        began = time.monotonic()
        with pytest.raises(LLMBusy, match="没有进展"):
            llm.chat([Message("user", "你好")])
        assert time.monotonic() - began < 2
    finally:
        server.shutdown()


def test_a_queued_request_that_only_gets_keep_alives_gives_up_and_frees_its_place():
    """服务忙、请求排着队时只发保活空行：到时间就断开，后面的请求接着能问。"""
    import time
    from http.server import BaseHTTPRequestHandler

    import pytest

    from cyber_worker.engine.ports.llm import LLMBusy, Message
    from cyber_worker.infra.llm.client import OpenAICompatLLM, first_wait
    from cyber_worker.infra.llm.gate import gate_for

    class Queued(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for _ in range(40):
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass

        def log_message(self, *a):
            pass

    server = _serve(Queued)
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        began = time.monotonic()
        with pytest.raises(LLMBusy, match="没有进展"):
            OpenAICompatLLM(url, "m", timeout=0.5).chat([Message("user", "你好")], think=True)
        assert time.monotonic() - began < 2
        assert gate_for(url).active == 0
    finally:
        server.shutdown()
    assert first_wait(b"x" * 300_000, 60, 1.0) == 300  # 速度测得离谱也不会等几十分钟


def test_a_server_loading_its_model_is_unavailable_not_an_answer():
    from http.server import BaseHTTPRequestHandler

    import pytest

    from cyber_worker.engine.ports.llm import LLMBusy, Message
    from cyber_worker.infra.llm.client import OpenAICompatLLM

    class Loading(BaseHTTPRequestHandler):
        def do_POST(self):
            body = b'{"error":{"message":"Loading model","code":503}}'
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = _serve(Loading)
    try:
        llm = OpenAICompatLLM(f"http://127.0.0.1:{server.server_port}/v1", "m", timeout=5)
        with pytest.raises(LLMBusy, match="暂时不可用"):
            llm.chat([Message("user", "你好")])
    finally:
        server.shutdown()


def test_first_wait_grows_with_prompt():
    from cyber_worker.infra.llm.client import first_wait
    small = first_wait("短".encode() * 100, 60, 1000)
    big = first_wait(("字" * 90000).encode(), 60, 1000)
    assert small == 60  # 小提示照旧
    assert big > 100  # 6 万词元、每秒读 1000：两倍余量，不在读到一半时挂掉
    assert first_wait(("字" * 90000).encode(), 60, None) > big  # 没量过速度：按慢的算
