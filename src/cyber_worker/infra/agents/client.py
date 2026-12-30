"""ACP 客户端：起一个智能体子进程，标准输入输出上一行一条 JSON-RPC 2.0。

协议在各家的转接程序里走得比规范快（多出来的字段和通知很多），这里只认用得着的，别的一律略过。
"""

from __future__ import annotations

import itertools
import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cyber_worker.engine.ports.agents import AgentUnavailable

PROTOCOL = 1
AUTH_REQUIRED = -32000
NO_METHOD = -32601
LOG_TAIL = 300


class RpcError(RuntimeError):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code, self.data = code, data


class _Reply:
    def __init__(self) -> None:
        self.ready = threading.Event()
        self.result: Any = None
        self.error: Exception | None = None


class AcpClient:
    def __init__(self, cmd: list[str], cwd: Path, env: dict[str, str], log: Path,
                 on_notify: Callable[[str, dict], None], on_request: Callable[[Any, str, dict], None]) -> None:
        log.parent.mkdir(parents=True, exist_ok=True)
        self._log = log
        self._on_notify, self._on_request = on_notify, on_request
        self._ids = itertools.count(1)
        self._waiting: dict[int, _Reply] = {}
        self._lock = threading.Lock()
        self.info: dict = {}
        try:
            with log.open("wb") as err:
                self._p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                           text=True, encoding="utf-8", errors="replace", bufsize=1,
                                           start_new_session=sys.platform != "win32")
        except OSError as e:
            raise AgentUnavailable("启动不了：去 设置 › 智能体 重新装一次") from e
        threading.Thread(target=self._read, name="acp-read", daemon=True).start()

    def alive(self) -> bool:
        return self._p.poll() is None

    def _read(self) -> None:
        assert self._p.stdout is not None
        for line in self._p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if not isinstance(m, dict):
                continue
            if "method" in m:
                params = m.get("params") or {}
                if "id" in m:
                    self._on_request(m["id"], m["method"], params)
                else:
                    self._on_notify(m["method"], params)
            elif (got := self._waiting.pop(m.get("id") or 0, None)) is not None:
                if isinstance(e := m.get("error"), dict):
                    got.error = RpcError(int(e.get("code") or 0), str(e.get("message") or ""), e.get("data"))
                else:
                    got.result = m.get("result") or {}
                got.ready.set()
        for got in list(self._waiting.values()):
            got.error = AgentUnavailable(f"它中途退出了{self._why()}")
            got.ready.set()
        self._waiting.clear()

    def _why(self) -> str:
        try:
            tail = self._log.read_text(encoding="utf-8", errors="replace").strip()[-LOG_TAIL:]
        except OSError:
            return ""
        return f"：{tail.splitlines()[-1]}" if tail else ""

    def _send(self, message: dict) -> None:
        try:
            with self._lock:
                assert self._p.stdin is not None
                self._p.stdin.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False) + "\n")
                self._p.stdin.flush()
        except (OSError, ValueError) as e:
            raise AgentUnavailable(f"它已经退出了{self._why()}") from e

    def ask(self, method: str, params: dict) -> _Reply:
        """发出去不等：结果在返回的 _Reply 里。"""
        n, got = next(self._ids), _Reply()
        self._waiting[n] = got
        self._send({"id": n, "method": method, "params": params})
        if not self.alive() and not got.ready.is_set():
            got.error = AgentUnavailable(f"它已经退出了{self._why()}")
            got.ready.set()
        return got

    def call(self, method: str, params: dict, timeout: float = 60.0) -> dict:
        got = self.ask(method, params)
        if not got.ready.wait(timeout):
            raise AgentUnavailable("等了很久没有回应：过一会儿再试")
        if got.error is not None:
            raise got.error
        return got.result

    def notify(self, method: str, params: dict) -> None:
        self._send({"method": method, "params": params})

    def reply(self, rid: Any, result: dict) -> None:
        self._send({"id": rid, "result": result})

    def refuse(self, rid: Any) -> None:
        self._send({"id": rid, "error": {"code": NO_METHOD, "message": "Method not found"}})

    def initialize(self, name: str, version: str) -> dict:
        self.info = self.call("initialize", {"protocolVersion": PROTOCOL, "clientCapabilities": {"auth": {"terminal": True}},
                                             "clientInfo": {"name": name, "version": version}})
        return self.info

    def close(self) -> None:
        if not self.alive():
            return
        try:
            if sys.platform == "win32":
                self._p.terminate()
            else:
                os.killpg(self._p.pid, signal.SIGTERM)  # 它自己起的子进程一起结束
            self._p.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            self._p.kill()
