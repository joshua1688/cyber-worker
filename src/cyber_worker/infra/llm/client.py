"""模型客户端：兼容 OpenAI 的 /v1/chat/completions（Ollama、LM Studio、vLLM、llama.cpp server、云端厂商）。

只用标准库发请求，不加依赖。不发 response_format 之类各家支持不一的字段：要 JSON 由提示词要求、engine/llm.ask_json 解析。
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import suppress

from cyber_worker.engine import repetition
from cyber_worker.engine.llm import call_args
from cyber_worker.engine.ports.llm import (
    LLMBusy,
    LLMCancelled,
    LLMError,
    LLMOverflow,
    LLMQuota,
    LLMTooLong,
    LLMUnavailable,
    Message,
    cancel_event,
    exchange_sink,
    request_owner,
    text_reader,
    token_meter,
)
from cyber_worker.infra.llm import request_log, token_usage
from cyber_worker.infra.llm.gate import MIN_OUT, free_idle, gate_for, probe, probe_now, step_aside
from cyber_worker.infra.llm.gate import quick as quick_ask
from cyber_worker.infra.llm.gate import small as small_ask
from cyber_worker.infra.llm.quota import explain
from cyber_worker.infra.llm.stats import ThreadStats

# 一步最多想多少词元：到了就收住，照想到的直接做（llama.cpp 支持按请求限）。多半是在脑子里把资料、回答先抄一遍；
# 不限的话常常想满 MAX_THINK 被掐断，再从头问一次
THINK_TOKENS = 1500
THINK_ENOUGH = "\n想得够多了，按上面想到的直接做。\n"
MAX_THINK = 150.0  # 一次回答从第一个字出来起最多写多久（50 token/秒 约 7500 个）：再久多半是想绕了
THINK_LIMIT = 90.0  # 限了 THINK_TOKENS 的（慢的时候也就一分钟），这么久还一个字没写：没照限额停下，不用等满 MAX_THINK
MAX_QUICK = 40.0  # 不写思考时的回答只有几百字（实测 3 秒），从第一个字起写这么久多半是在原地打转，停下重问
WARM_TRIES = 5  # 预热被打断后最多补几次
WARM_IDLE = 5.0  # 这么久没有别的请求才补预热
METER_EVERY = 0.5  # 出字速度隔这么多秒报一次（录像、直播左上角的数字）
PREFILL_MIN = 64  # 读提示少于这么多个词元（几乎全命中缓存）：太快，算不出像样的速度，不报
WRITE_MORE = 60.0  # 想完开始写了，再多给这么久
THOUGHT_KEPT = 3000  # 想超时的，留最后这么多字给下一问接着用
LOOP_SPAN, LOOP_UNIT = 400, 24  # 最后这么多字是同一小段（不超过这么长）一遍遍重复：复读卡住了（degenerate repetition）
ALIVE_IDLE, ALIVE_EVERY, ALIVE_TRIES = 10, 5, 3  # 连接安静这么多秒就探一下对方还在不在、隔几秒再探、几次没回应算断
CONNECT_TIMEOUT = 5.0  # 连上服务最多等多久：机器关了时，连接要等满读超时（60 秒）才失败，还会再问一次

# 千问等会先写一段思考：<think>…</think>。有的服务把开头的 <think> 放进了提示词模板，回答里只剩结尾的 </think>
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_THINK_TAIL = re.compile(r"^.*?</think>", re.S | re.I)


class _NoConnect(ConnectionError):
    """连接在 CONNECT_TIMEOUT 内没建立：和「连上了但模型半天没动静」分开说。"""


def _keep_alive(sock: socket.socket) -> None:
    """TCP 保活：模型那台机器断电、睡着时不会通知这边，光等读超时要好几分钟；探活由对方的系统回应，模型想得慢不受影响。"""
    options = ((("TCP_KEEPIDLE", "TCP_KEEPALIVE"), ALIVE_IDLE), (("TCP_KEEPINTVL",), ALIVE_EVERY),  # macOS 上叫 TCP_KEEPALIVE
               (("TCP_KEEPCNT",), ALIVE_TRIES))
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for names, value in options:
            code = next((getattr(socket, n) for n in names if hasattr(socket, n)), None)
            if code is not None:
                sock.setsockopt(socket.IPPROTO_TCP, code, value)
    except OSError:
        pass  # 系统不让设：照旧等读超时


def _short_connect(conn: http.client.HTTPConnection, connect) -> None:
    """建连接用短超时，连上以后的读写照旧用请求给的超时。"""
    read = conn.timeout
    conn.timeout = CONNECT_TIMEOUT if not isinstance(read, (int, float)) else min(CONNECT_TIMEOUT, read)
    try:
        connect()
    except TimeoutError as e:
        raise _NoConnect(f"{conn.timeout:.0f} 秒没连上") from e
    finally:
        conn.timeout = read
    conn.sock.settimeout(read if isinstance(read, (int, float)) else None)
    _keep_alive(conn.sock)
    if (line := getattr(_dialing, "line", None)) is not None:
        line.sock = conn.sock


class _Line:
    """一次请求用的连接：叫停时另一个线程拿它断开。"""
    sock: socket.socket | None = None


_dialing = threading.local()  # 这条线程正在发的请求（连上以后把连接记在上面）


class _HTTP(http.client.HTTPConnection):
    def connect(self) -> None:
        _short_connect(self, super().connect)


class _HTTPS(http.client.HTTPSConnection):
    def connect(self) -> None:
        _short_connect(self, super().connect)


class _HTTPHandler(urllib.request.HTTPHandler):
    def do_open(self, http_class, req, **kw):
        return super().do_open(_HTTP, req, **kw)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def do_open(self, http_class, req, **kw):
        return super().do_open(_HTTPS, req, **kw)


_opener = urllib.request.build_opener(_HTTPHandler, _HTTPSHandler)


def strip_think(text: str) -> str:
    text = _THINK.sub("", text)
    text = _THINK_TAIL.sub("", text)
    return text.strip()


def _whole_answer(raw: bytes, calls: dict[int, dict] | None = None) -> str:
    try:
        message = json.loads(raw)["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise LLMError(f"模型回的内容读不懂：{raw[:200]!r}") from e
    if calls is not None:
        for i, call in enumerate(message.get("tool_calls") or []):
            fn = call.get("function") or {}
            calls[i] = {"name": fn.get("name", ""), "arguments": fn.get("arguments", "")}
    return message.get("content") or ""


def _timings(payload: bytes) -> dict:
    """流里带的用量：llama.cpp 的 timings（读了几个词、几个来自缓存、读用了多久），或 OpenAI 写法的 usage。"""
    try:
        got = json.loads(payload)
    except ValueError:
        return {}
    t, u = got.get("timings") or {}, got.get("usage") or {}
    out = {"prompt": t.get("prompt_n", u.get("prompt_tokens")), "cached": t.get("cache_n",
           (u.get("prompt_tokens_details") or {}).get("cached_tokens")),
           "prompt_ms": t.get("prompt_ms"), "out": t.get("predicted_n", u.get("completion_tokens"))}
    return {k: round(v) if isinstance(v, float) else v for k, v in out.items() if isinstance(v, int | float)}


_PREFILL: dict[str, float] = {}  # 每个服务上一次实测的读提示速度（每秒词元数）：这次读的时候先拿它顶着
CHARS_PER_TOKEN = 1.5  # 估提示有多少词元：中文约一个半字一个词元，往多里估
PREFILL_GUESS = 400.0  # 还没量过读提示速度时按这么慢算
FIRST_MARGIN = 2.0  # 读提示的预计用时乘这么多，才算「没有动静」
FIRST_MAX = 300.0  # 放宽也有上限：测到的速度偶尔低得离谱（和别的请求挤在一起），照它算会等上几十分钟


def first_wait(data: bytes, base: float, speed: float | None) -> float:
    """等第一段回来最多多久：缓存没命中时，大提示要读很久，读的时候一个字都不回；
    按提示长短和测过的读提示速度放宽，不然读到一半就被当成断线挂掉，重问又得从头读。"""
    tokens = len(data.decode("utf-8", "replace")) / CHARS_PER_TOKEN
    return max(base, min(tokens / (speed or PREFILL_GUESS) * FIRST_MARGIN, FIRST_MAX))


def prefill_speed(stats: dict) -> float | None:
    """一次请求读提示的速度：llama.cpp 的 timings 有读了几个词（不含缓存）、用了几毫秒；
    别的服务用 usage 里的词数减缓存，除以等到第一段回来的秒数（含一点网络时间）。算不出返回 None。"""
    prompt, cached = stats.get("prompt") or 0, stats.get("cached") or 0
    if stats.get("prompt_ms"):
        n, sec = prompt, stats["prompt_ms"] / 1000  # llama.cpp：prompt_n 本来就不含缓存命中的
    else:
        n, sec = prompt - cached, stats.get("first") or 0.0
    return round(n / sec, 1) if n >= PREFILL_MIN and sec > 0.05 else None


def _progress_speed(payload: bytes) -> float | None:
    """llama.cpp 读提示时报的进度（return_progress）→ 到现在为止的读提示速度；不是进度、还算不出返回 None。"""
    try:
        p = json.loads(payload).get("prompt_progress") or {}
    except ValueError:
        return None
    done, ms = (p.get("processed") or 0) - (p.get("cache") or 0), p.get("time_ms") or 0
    return round(done / (ms / 1000), 1) if done >= PREFILL_MIN and ms >= 300 else None


def _progress_read(payload: bytes) -> int:
    """读提示的进度报到读了多少词元；读不出来算 -1。"""
    try:
        return int((json.loads(payload).get("prompt_progress") or {}).get("processed") or 0)
    except (ValueError, TypeError, AttributeError):
        return -1


UNAVAILABLE = 503  # 服务暂时不可用（正在加载模型、过载）：稍后再试，不是模型回了什么


class Meter:
    """一次请求的速度（每秒词元数），报给 meter_on 挂的回调：
    读提示时报 read + 读提示速度（服务报进度就边读边报，不报就先报上一次实测的）；
    出字时流式每段大约一个词元，边出边按段数估，隔 METER_EVERY 秒报一次；问完有服务给的词元数就用它算这次的平均。
    没挂回调就什么都不做。"""

    def __init__(self, report, guess: float | None = None):
        self.report, self.n, self.first, self.sent = report, 0, 0.0, 0.0
        if report is not None:
            report("read", guess)

    def prefill(self, tps: float) -> None:
        if self.report is not None and not self.n:
            self.report("read", tps)

    def chunk(self) -> None:
        if self.report is None:
            return
        now = time.monotonic()
        if not self.n:
            self.first = now
        self.n += 1
        if now - self.sent >= METER_EVERY and now - self.first > 0.2:
            self.sent = now
            self.report("out", round(self.n / (now - self.first), 1))

    def done(self, out=None, pre: float | None = None) -> None:
        if self.report is None:
            return
        if pre is not None:  # 这次读提示的实测速度（读完才算得准）
            self.report("pre", pre)
        spent = time.monotonic() - self.first if self.n else 0.0
        tokens = out if isinstance(out, int) and out > 0 else self.n
        self.report("idle", round(tokens / spent, 1) if spent > 0.2 and tokens else None)


def _lean(messages: list) -> list:
    """要记下的消息：图片换成占位（base64 太大，又看不出什么），文字原样。"""
    out = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            content = [p if p.get("type") == "text" else {"type": p.get("type", "image"), "omitted": True}
                       for p in content if isinstance(p, dict)]
        out.append({**m, "content": content})
    return out


def looping(text: str) -> bool:
    """回答的末尾卡在复读：最后 LOOP_SPAN 个字整段是同一小段重复出来的（「</br>」写满一屏这种）。"""
    tail = text[-LOOP_SPAN:]
    if len(tail) < LOOP_SPAN or not tail.strip():
        return False
    for n in range(1, LOOP_UNIT + 1):
        unit = tail[-n:]
        if unit.strip() and (unit * (LOOP_SPAN // n + 1))[-LOOP_SPAN:] == tail:
            return True
    return False


def _reasoning(payload: bytes) -> str:
    """思考过程单独发的服务（reasoning_content）：只拿来查有没有复读。"""
    try:
        return json.loads(payload)["choices"][0]["delta"].get("reasoning_content") or ""
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""


_OVERFLOW = re.compile(r"context[ _](?:size|length|window)|exceeds? the (?:available )?context|maximum context", re.I)


def _raise_streamed(payload: bytes) -> None:
    """已经开始回（HTTP 200）才出的错，服务写在流里：{"error": {code, message}}。不认出来就成了空回答。"""
    try:
        got = json.loads(payload)
    except ValueError:
        return
    error = got.get("error") if isinstance(got, dict) else None
    if not error or got.get("choices"):
        return
    words = str(error.get("message") or error) if isinstance(error, dict) else str(error)
    if _OVERFLOW.search(words):
        raise LLMOverflow(f"内容太长，模型一次装不下：{words[:200]}")
    if isinstance(error, dict) and error.get("code") == UNAVAILABLE:
        raise LLMBusy(f"模型服务暂时不可用：{words[:200]}")
    raise LLMError(f"模型服务报错：{words[:200]}")


def _delta(payload: bytes, calls: dict[int, dict] | None = None) -> str:
    try:
        delta = json.loads(payload)["choices"][0]["delta"]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""  # 有的服务夹着用量之类的块，跳过
    if calls is not None:
        for call in delta.get("tool_calls") or []:
            got = calls.setdefault(int(call.get("index", 0)), {"name": "", "arguments": ""})
            fn = call.get("function") or {}
            got["name"] += fn.get("name") or ""
            got["arguments"] += fn.get("arguments") or ""
    return delta.get("content") or ""


WRITTEN_END = "</tool_call>"


def _written_call(text: str) -> tuple[str, dict] | None:
    """回答里写着的第一段 {"tool": …, "args": {…}}：变成（工具名, 参数），think 这些外层的字段也放进参数里，和原生调用一样。"""
    start = text.find("{")
    while start != -1:
        try:
            got, _ = json.JSONDecoder().raw_decode(text[start:])
        except json.JSONDecodeError as e:
            if e.pos >= len(text[start:].rstrip()) or e.msg.startswith("Unterminated"):
                return None  # 外层还没写完：不把里面的某一步当成整个调用
            start = text.find("{", start + 1)
            continue
        if isinstance(got, dict) and isinstance(got.get("tool"), str):
            return got["tool"], call_args(got)
        start = text.find("{", start + 1)
    return None


QUOTA_WAITS = 3       # 每分钟的额度用完了，自动等几次再问
GOOGLE = "generativelanguage.googleapis.com"
# Gemini 的每次工具调用带一段「思考签名」，接着问时要原样带回，不带就报 400。我们的历史里存的是整理过的参数，
# 和它当时写的不一定一样，所以用谷歌给的这个占位值（表示不核对签名）
GOOGLE_SIGNATURE = {"google": {"thought_signature": "skip_thought_signature_validator"}}
GOOGLE_EFFORTS = {"minimal", "low", "medium", "high"}


def _wire(m: Message, google: bool = False) -> dict:
    """一条消息的线上格式；带图片时按 OpenAI 多模态写法拆成文字段 + 图片段（data URL）。
    工具调用照 OpenAI 的写法：assistant 带 tool_calls，回它的是 role 为 tool、带 tool_call_id 的消息。"""
    if m.tool_call is not None:
        name, args = m.tool_call
        return {"role": "assistant", "content": m.content, "tool_calls": [
            {"id": m.call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
             **({"extra_content": GOOGLE_SIGNATURE} if google else {})}]}
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.call_id, "content": m.content}
    if not m.images:
        return {"role": m.role, "content": m.content}
    parts: list[dict] = [{"type": "text", "text": m.content}]
    for img in m.images:
        mime = "image/png" if img[:4] == b"\x89PNG" else "image/jpeg"
        parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(img).decode()}"}})
    return {"role": m.role, "content": parts}


class OpenAICompatLLM(ThreadStats):
    def __init__(self, base_url: str, model: str, *, api_key: str | None = None, timeout: float = 60,
                 effort: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.google = GOOGLE in base_url
        self.suggest = ""  # 额度不够时建议换成哪个模型
        self.provider = "custom"  # 哪一家（设置 › 模型服务 里的编号）：用量按它记
        self.usage_ok = True  # 服务认「写完顺带报用量」；不认时第一次报错就记下来
        self.timeout = timeout  # 多久没有一点动静算断线：模型还在写就一直等，只受 MAX_THINK 限制
        self.quick = True  # 不写思考过程
        self.tools_ok = True  # 服务支持原生 tool calling；不支持时第一次报错就记下来
        self.effort = effort  # 要想时想多深（reasoning_effort）；服务不认就清空，以后不再带
        # 上一次回答的用时：first = 第一段回来前等了几秒（大半是读提示）；服务给了就带上读了几个词、几个是缓存里的
        ThreadStats.__init__(self)

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        url = f"{self.base_url}{path}"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with _opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:  # 连上了，服务说不行
            detail = e.read().decode("utf-8", "replace")[:300]
            if e.code == UNAVAILABLE:
                raise LLMBusy(f"模型服务暂时不可用（{self.base_url}）：{detail}") from e
            raise LLMError(f"模型服务报错（{e.code}）：{detail}", e.code) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            reason = getattr(e, "reason", e)
            raise LLMUnavailable(f"连不上模型（{self.base_url}）：{reason}") from e
        try:
            return json.loads(raw)
        except ValueError as e:
            raise LLMError(f"模型回的不是 JSON：{raw[:200]!r}") from e

    def chat(self, messages: list[Message], *, max_tokens: int | None = None,
             temperature: float | None = None, think: bool = False, max_seconds: float | None = None) -> str:
        if not self.model:
            raise LLMError("还没选模型：在 config.toml 的 [llm] 里填 model")
        body: dict = {"model": self.model, "messages": [_wire(m, self.google) for m in messages]}
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if temperature is not None:
            body["temperature"] = temperature
        return strip_think(self._ask(body, think, max_seconds))

    def _ask(self, body: dict, think: bool = False, max_seconds: float | None = None) -> str:
        """没要求思考就请模型别写思考过程（同一个回答快 3 倍多，实测 2.6 秒 → 0.7 秒）。不认这个字段的服务报错就不再带。"""
        if think or not self.quick:
            return self._thinking(body)  # 要想，或服务不认「别想」：可能会想很久
        try:
            return self._stream({**body, **self._no_think()}, limit=max_seconds or MAX_QUICK)
        except LLMError as e:
            if e.status not in (400, 422):
                raise
            self.quick = False
            return self._thinking(body)

    def _no_think(self) -> dict:
        """请模型别写思考过程的字段：谷歌只认 reasoning_effort，别的（本地服务）用 chat template 的开关。"""
        return {"reasoning_effort": "none"} if self.google else {"chat_template_kwargs": {"enable_thinking": False}}

    def _thinking(self, body: dict, calls: dict[int, dict] | None = None, limit: float | None = None) -> str:
        """要想的一问：带上想多深（effort）。服务不认这个字段（400 / 422）就记下来，去掉再问。"""
        def ask(b: dict) -> str:
            return self._stream(b, calls, limit) if calls is not None else self._stream(b, limit=limit)
        if not self.effort:
            return ask(body)
        if self.google:
            deep = {"reasoning_effort": self.effort if self.effort in GOOGLE_EFFORTS else "high"}
        else:
            deep = {"chat_template_kwargs": {**(body.get("chat_template_kwargs") or {}), "reasoning_effort": self.effort}}
        try:
            return ask({**body, **deep})
        except LLMError as e:
            if e.status not in (400, 422):
                raise
            self.effort = ""
            return ask(body)

    def warm(self, messages: list[Message], tools: list[dict], wanted: Callable[[], bool] = lambda: True,
             eager: bool = False) -> bool:
        """只为让服务把这段前缀读进缓存：和真问一样带工具、一样的想法设置，只要一个字，回答不要。
        wanted：还要不要预热。两步之间没在问模型不等于空闲：这时插进来，正在做的那件的缓存会被挤掉。
        eager：一件事刚交差时用：不等小请求，只试一次——让了路就说明下一件已经来了，再补只会冲掉它的。"""
        if not self.model:
            return False
        body: dict = {"model": self.model, "messages": [_wire(m, self.google) for m in messages], "tools": tools,
                      "tool_choice": "required", "max_tokens": 1}
        gate = gate_for(self.base_url)
        probe_now(gate, self.base_url)
        for _ in range(1 if eager else WARM_TRIES):  # 还没开始读时别的请求一来就让路，空下来再补
            if not wanted():
                return False
            try:
                with step_aside(threading.Event(), eager):
                    self._thinking(body, {}, limit=MAX_THINK)
                return True
            except LLMCancelled:
                if not eager:
                    gate.wait_idle(WARM_IDLE)
            except (LLMError, LLMTooLong, OSError):
                return False
        return False

    def chat_tool(self, messages: list[Message], tools: list[dict], *, temperature: float | None = None,
                  think: bool = False, max_seconds: float | None = None, deep: bool = False) -> tuple[str, dict] | None:
        """原生 tool calling：tools 是 OpenAI 格式的工具定义，模型必须调一个。返回（工具名, 参数）；没调工具返回 None。
        服务不支持（报 400 / 422 / 500）就记下来，以后不再试，调用方退回让模型写 JSON。
        deep：这一步要往深里想（下棋这类），不限 THINK_TOKENS。"""
        if not self.model:
            raise LLMError("还没选模型：在 config.toml 的 [llm] 里填 model")
        if not self.tools_ok:
            return None
        body: dict = {"model": self.model, "messages": [_wire(m, self.google) for m in messages],
                      "tools": tools, "tool_choice": "required"}
        if temperature is not None:
            body["temperature"] = temperature
        calls: dict[int, dict] = {}
        try:
            text = None
            if not think and self.quick:
                try:
                    text = self._stream({**body, **self._no_think()}, calls, limit=max_seconds or MAX_QUICK)
                except LLMError as e:
                    if e.status not in (400, 422):
                        raise
                    self.quick = False  # 服务不认「别想」这个字段：以后不带，工具照样能用
            if text is None:
                brief = {} if deep or not gate_for(self.base_url).slots else \
                    {"reasoning_budget_tokens": THINK_TOKENS, "reasoning_budget_message": THINK_ENOUGH}
                text = self._thinking({**body, **brief}, calls, limit=THINK_LIMIT if brief else MAX_THINK)
        except LLMError as e:
            if e.status in (400, 422, 500, 501):
                self.tools_ok = False
                return None
            raise
        if not calls:
            return _written_call(strip_think(text))  # 模型把调用写成了字（服务没认出来）：照字面读
        first = calls[min(calls)]
        try:
            args = json.loads(first.get("arguments") or "{}")
        except ValueError:
            args = None
        return (first.get("name", ""), args if isinstance(args, dict) else {"_bad": first.get("arguments", "")})

    def _stream(self, body: dict, calls: dict[int, dict] | None = None, limit: float | None = None) -> str:
        """过闸门再问（几个帮手同时问同一个服务时，一次放几个由实测定，infra/llm/gate）；问完报出字速度。
        超时（limit / MAX_THINK）在拿到名额以后才开始算：排队的时间不算想太久。"""
        gate = gate_for(self.base_url)
        tokens, began, crowded, waited = gate.sizer.tokens(body), time.monotonic(), False, 0
        pause = 0.0
        while True:
            with gate.slot(small_ask(body), tokens, request_owner(), alone=crowded,
                           quick=quick_ask(body)) as together:
                if crowded:  # 闲着的槽位里上一件事的内容也占地方：先腾掉，不然单独问还是装不下
                    free_idle(self.base_url)
                queued = time.monotonic() - began
                try:
                    with gate.lane(body) as sent:
                        text = self._timed_send(sent, calls, limit, began, queued)
                except LLMOverflow:
                    if crowded or small_ask(body):
                        raise
                    crowded = True  # 和别的一起算装不下：等别的算完，单独再问一次
                    if calls is not None:
                        calls.clear()
                except LLMQuota as e:
                    if e.wait is None or waited >= QUOTA_WAITS:
                        raise
                    waited += 1
                    pause = e.wait
                else:
                    break
            if pause:  # 名额先还回去再等：每分钟的额度过一会儿就有了
                _sleep(pause)
                pause = 0.0
        if crowded:
            self.stats["crowded"] = True
        read = (self.stats.get("prompt") or 0) + ((self.stats.get("cached") or 0) if self.stats.get("prompt_ms") else 0)
        gate.sizer.learn(body, read)
        probe(gate, self.base_url)  # 连得上：后台问一次它能同时处理几个
        out, first, spent = self.stats.get("out") or 0, self.stats.get("first") or 0.0, self.stats.get("all") or 0.0
        gate.reread(request_owner(), first)
        if together and out >= MIN_OUT and spent - first > 0.2:
            gate.report(out / (spent - first), together)
        return text

    def _timed_send(self, body: dict, calls: dict[int, dict] | None, limit: float | None, began: float,
                    queued: float) -> str:
        """问一次，把排队多久、没问成的是为什么也记下来：慢在排队、重问还是慢在算，记录里要看得出。"""
        sink, error = exchange_sink(), ""
        had = len(sink) if sink is not None else 0
        try:
            try:
                return self._send(body, calls, limit)
            except LLMError as e:
                if not self.usage_ok or e.status not in (400, 422) or "stream_options" not in str(e):
                    raise
                self.usage_ok = False  # 老服务不认「顺带报用量」：不要了，再问一次
                return self._send(body, calls, limit)
        except (LLMError, LLMTooLong, LLMCancelled) as e:
            error = type(e).__name__
            raise
        finally:
            self.stats.update({"queued": round(queued, 2), **({"error": error} if error else {})})
            request_log.record(body, self.stats, time.monotonic() - began)
            token_usage.record(self.provider, str(body.get("model") or self.model), self.stats)
            if sink is not None:
                if len(sink) == had:  # 没问成：也占一条
                    sink.append({"messages": _lean(body.get("messages") or []), "tools": len(body.get("tools") or []),
                                 "reply": "", "calls": []})
                sink[-1].update(stats=dict(self.stats), began=began)

    def _send(self, body: dict, calls: dict[int, dict] | None = None, limit: float | None = None) -> str:
        """边写边收：本地模型想得久是常事，只要还在写就不算断线。服务不支持流式就按整段读。
        calls：给了就把工具调用（名字、一段段的参数）收进去。"""
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        progress = gate_for(self.base_url).slots > 0  # llama.cpp：读提示时让它报进度，读的速度边读边显示
        data = json.dumps({**body, "stream": True, **({"return_progress": True} if progress else {}),
                           **({"stream_options": {"include_usage": True}} if self.usage_ok else {})},
                          ensure_ascii=False).encode()
        req = urllib.request.Request(f"{self.base_url}/chat/completions", data=data, headers=headers, method="POST")
        wait = first_wait(data, self.timeout, _PREFILL.get(self.base_url))
        began = time.monotonic()
        parts: list[str] = []
        first: float | None = None
        thought, checked = "", 0
        self.stats = {}
        meter = Meter(token_meter(), _PREFILL.get(self.base_url))
        hang_up: threading.Event | None = None
        moved, read_so_far = began, -1  # 最近一次有进展（出字，或读提示的进度往前走了）
        line_out = _dialing.line = _Line()
        try:
            hang_up = _hang_up_on_cancel(line_out)  # 叫停了：连接马上断开；看图时响应头也要等很久，从连上就开始盯
            with _opener.open(req, timeout=wait) as resp:
                if "event-stream" not in resp.headers.get("Content-Type", ""):
                    return _whole_answer(resp.read(), calls)
                for line in resp:
                    cap = MAX_THINK if limit is None else limit
                    if limit in (MAX_THINK, THINK_LIMIT) and (calls or any(parts)):  # 想完了、正在写：写到一半掐断就全白写了
                        cap = MAX_THINK + WRITE_MORE
                    # 从第一个字出来才算：读提示词（缓存没命中、别的帮手也在用模型）慢是正常的，不算想太久
                    if first is not None and time.monotonic() - began - first > cap:
                        tail = "".join(parts)[-600:] + "".join(c.get("arguments", "") for c in (calls or {}).values())[-600:]
                        raise LLMTooLong(f"模型想了 {cap:.0f} 秒还没想完", tail, thought[-THOUGHT_KEPT:])
                    if not line.startswith(b"data:"):
                        # 排着队时服务只发保活的空行：连接一直有字节，套接字的读超时不会触发，要自己看有没有进展
                        if first is None and time.monotonic() - moved > wait:
                            raise LLMBusy(f"模型 {wait:.0f} 秒没有进展（{self.base_url}）")
                        continue
                    payload = line[5:].strip()
                    if payload == b"[DONE]":
                        break
                    if b'"prompt_progress"' in payload:  # 读提示的进度：不是回答，不算出了第一个字
                        if (tps := _progress_speed(payload)) is not None:
                            meter.prefill(tps)
                        now = time.monotonic()
                        if (got := _progress_read(payload)) > read_so_far:
                            moved, read_so_far = now, got
                        elif now - moved > self.timeout:  # 一直报进度、进度却不动：服务卡住了，按断线算
                            raise LLMBusy(f"模型 {self.timeout:.0f} 秒读提示没有进展（{self.base_url}）")
                        continue
                    if b'"error"' in payload:
                        _raise_streamed(payload)
                    moved = time.monotonic()
                    if first is None:
                        first = time.monotonic() - began
                    meter.chunk()
                    if b'"timings"' in payload or b'"usage"' in payload:
                        self.stats.update(_timings(payload))
                    parts.append(_delta(payload, calls))
                    if parts[-1] and (reader := text_reader()) is not None:
                        reader(parts[-1])
                    if b"reasoning_content" in payload:
                        thought = (thought + _reasoning(payload))[-max(THOUGHT_KEPT, 2 * LOOP_SPAN):]
                    checked += 1
                    if checked % 20 == 0 and (looping("".join(parts[-LOOP_SPAN:])) or looping(thought[-2 * LOOP_SPAN:])):
                        tail = ("".join(parts) or thought)[-600:]  # 卡在复读：不等满时限，马上停下重问（省下最多一两分钟）
                        raise LLMTooLong(f"模型在复读，第 {time.monotonic() - began:.0f} 秒停下", tail, looped=True)
                    if checked % 40 == 0:  # 变着说法来回说同样的话：回答装在工具参数里时也查
                        reply = calls[max(calls)]["arguments"] if calls else "".join(parts)
                        if looping(reply) or repetition.stuck_at(reply) >= 0:
                            raise LLMTooLong(f"模型在复读，第 {time.monotonic() - began:.0f} 秒停下", reply[-600:], looped=True,
                                             written=repetition.written(reply))
                    if calls is not None and not calls and WRITTEN_END in parts[-1] and _written_call("".join(parts)):
                        break  # 把调用写成了字，写完一遍还会接着重复写：读到一遍就够了
                    if not calls and "}" in parts[-1] and _answered_then_more("".join(parts)):
                        break  # 回答写完了还在接着写（复读同一段、一直写「}」）：收下写完的那一个
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            if e.code in (402, 429):
                raise explain(raw, self.model, gate_for(self.base_url).sizer.tokens(body), suggest=self.suggest,
                              retry_after=e.headers.get("Retry-After"), status=e.code) from e
            detail = raw[:300]
            if e.code == UNAVAILABLE:
                raise LLMBusy(f"模型服务暂时不可用（{self.base_url}）：{detail}") from e
            if _OVERFLOW.search(detail):
                raise LLMOverflow(f"内容太长，模型一次装不下：{detail}") from e
            raise LLMError(f"模型服务报错（{e.code}）：{detail}", e.code) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, AttributeError) as e:
            if (stop := cancel_event()) is not None and stop.is_set():
                raise LLMCancelled("叫停了") from e
            if isinstance(e, (ValueError, AttributeError)):
                raise
            reason = getattr(e, "reason", e)
            if isinstance(reason, TimeoutError) and reason.errno is None:  # 读超时；带 errno 的是探活没回应、连接断了
                raise LLMUnavailable(f"模型 {wait:.0f} 秒没有动静（{self.base_url}）") from e
            raise LLMUnavailable(f"连不上模型（{self.base_url}）：{reason}") from e
        finally:
            _dialing.line = None
            if hang_up is not None:
                hang_up.set()
            self.stats.update({"first": round(first or 0.0, 2), "all": round(time.monotonic() - began, 2)})
            pre = prefill_speed(self.stats)
            if pre is not None:
                self.stats["prefill"] = _PREFILL[self.base_url] = pre
            meter.done(self.stats.get("out"), pre)
        if (stop := cancel_event()) is not None and stop.is_set():
            raise LLMCancelled("叫停了")
        if (sink := exchange_sink()) is not None:  # 调试模式：这一问发了什么、模型回了什么，原样记下（图片不存）
            sink.append({"messages": _lean(body.get("messages") or []), "tools": len(body.get("tools") or []),
                         "reply": "".join(parts), "calls": [dict(c) for c in (calls or {}).values()],
                         "stats": dict(self.stats)})
        return "".join(parts)

    def models(self) -> list[str]:
        """服务上有哪些模型（设置里选模型用）。"""
        data = self._request("GET", "/models")
        try:
            return [m["id"] for m in data["data"]]
        except (KeyError, TypeError) as e:
            raise LLMError(f"模型列表读不懂：{str(data)[:200]}") from e


def _sleep(seconds: float) -> None:
    """等一会儿；叫停了马上不等。"""
    stop = cancel_event()
    if stop is None:
        time.sleep(seconds)
    elif stop.wait(seconds):
        raise LLMCancelled("叫停了")


def _hang_up_on_cancel(line: _Line) -> threading.Event | None:
    """这条线程挂着停止信号时，起一个小线程盯着：一叫停就关掉连接（读提示词那几十秒一个字都不来，读的地方停不下来）。
    返回「这次读完了」的信号，读完置位，小线程就走。"""
    stop = cancel_event()
    if stop is None:
        return None
    done = threading.Event()

    def watch() -> None:
        while not done.is_set():
            if stop.wait(0.2) and line.sock is not None:  # 还没连上：等连上再断（连接本身很快就会超时）
                with suppress(OSError):
                    line.sock.shutdown(socket.SHUT_RDWR)  # 只关文件对象叫不醒另一个线程里卡着的读
                return
            if stop.is_set():
                time.sleep(0.05)

    threading.Thread(target=watch, daemon=True, name="llm-hang-up").start()
    return done


def api_key(env_file: str | os.PathLike = ".env") -> str | None:
    """LLM_API_KEY：先看环境变量，再看 .env（只认这一项，其余行不管）。本地模型一般不用。"""
    if os.environ.get("LLM_API_KEY"):
        return os.environ["LLM_API_KEY"]
    try:
        with open(env_file, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key.strip() == "LLM_API_KEY":
            return value.split("#", 1)[0].strip().strip("'\"") or None
    return None


def _answered_then_more(text: str) -> bool:
    """想完以后已经写出一个完整的 JSON 对象，后面又接着写了别的字：本地模型复读时会这样，一直写到超时。"""
    if "<think>" in text:
        if "</think>" not in text:
            return False
        text = text.split("</think>", 1)[1]
    start = text.find("{")
    if start < 0:
        return False
    depth, quoted, escaped = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if quoted:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                quoted = False
            continue
        if c == '"':
            quoted = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return bool(text[i + 1:].strip())
    return False
