"""智能体干活的过程（直播窗里的「终端」）：它说的话、跑的命令和输出、改的行，照它发来的原样按先后排好。
只收它真发来的，不改写、不补编。命令输出 Codex 一行行实时给（terminal_output_delta），Claude Code 跑完才一次给（rawOutput）。
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from typing import Any

from cyber_worker.engine import agent_steps
from cyber_worker.engine.ports.agents import ToolStep

OUT_MAX = 40_000     # 一条命令的输出最多留最后这么多字
SAY_MAX = 40_000
BLOCKS_MAX = 2_000   # 很长的活：最多留最近这么多块
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")


def clean(text: str) -> str:
    """终端里看到的样子：去掉颜色控制符；进度条用 \\r 反复重写的那一行只留最后一次。"""
    text = _ANSI.sub("", text).replace("\r\n", "\n")
    return "\n".join(line.rstrip("\r").rsplit("\r", 1)[-1] for line in text.split("\n"))


def _ink(text: str) -> int:
    """有多少个看得见的字。"""
    return len("".join(clean(text).split()))


def whole_of(u: dict) -> str:
    """跑完时一起给的整份输出。"""
    rows = [c for c in u.get("content") or [] if isinstance(c, dict) and c.get("type") == "content"]
    texts = [(c.get("content") or {}).get("text") for c in rows]
    return "".join(t for t in texts if isinstance(t, str))


class Terminal:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.version, self.over = 0, False
        self._clock = clock
        self._blocks: list[dict[str, Any]] = []
        self._of: dict[str, dict[str, Any]] = {}      # 哪一步 → 它的那块
        self._next = 0
        self._lock = threading.Lock()

    def _touch(self, b: dict) -> None:
        self.version += 1
        b["v"] = self.version

    def _add(self, kind: str) -> dict:
        self._next += 1
        b = {"id": self._next, "k": kind, "text": "", "out": "", "state": "", "at": self._clock(), "secs": 0, "lines": []}
        self._blocks.append(b)
        del self._blocks[:-BLOCKS_MAX]
        self._touch(b)
        return b

    def say(self, text: str) -> None:
        with self._lock:
            last = self._blocks[-1] if self._blocks else None
            b = last if last is not None and last["k"] == "say" else self._add("say")
            b["text"] = (b["text"] + text)[-SAY_MAX:]
            self._touch(b)

    def step(self, step: ToolStep, u: dict, asking: bool = False) -> None:
        """step 已经并进了 u 里的内容。改的行等真改成了才放；它在请示（asking）就先放出来给用户看。"""
        with self._lock:
            b = self._of.get(step.id)
            if b is None:
                if step.kind == "execute" and not step.command:
                    return  # 命令还没写完
                b = self._of[step.id] = self._add("cmd" if step.command else "do")
            was = (b["text"], b["state"], b["out"], b["lines"])
            b["text"] = step.command or agent_steps.words(step)
            over = step.state != "run"
            meta = u.get("_meta")
            delta = (meta if isinstance(meta, dict) else {}).get("terminal_output_delta")
            shown = b["k"] == "cmd" or step.state == "failed"  # 读文件、找东西：只写读了哪个，内容不放
            if isinstance(delta, dict) and shown:
                b["out"] = (b["out"] + str(delta.get("data") or ""))[-OUT_MAX:]
            elif over and shown and not b["out"] and isinstance(u.get("rawOutput"), str) and step.kind != "edit":
                b["out"] = u["rawOutput"][-OUT_MAX:]
            if over and b["out"] and (whole := whole_of(u)) and _ink(whole) >= _ink(b["out"]):
                b["out"] = whole[-OUT_MAX:]  # 一行行给的会漏掉开头、多出空行：跑完给的整份不比它少，用整份
            if over and not b["state"].startswith(("done", "failed")):
                b["secs"] = round(self._clock() - b["at"], 1)
            b["state"] = "refused" if step.refused else step.state
            if step.state == "done" or asking:
                b["lines"] = [[path, [list(x) for x in c.lines]] for path, c in step.edits.items()]
            elif step.state == "failed" and not step.refused:
                b["lines"] = []
            if (b["text"], b["state"], b["out"], b["lines"]) != was:
                self._touch(b)

    def halt(self) -> None:
        """手上的停了：还在跑的都记成停下。"""
        with self._lock:
            for b in self._blocks:
                if b["state"] == "run":
                    b.update(state="stopped", secs=round(self._clock() - b["at"], 1))
                    self._touch(b)

    def close(self) -> None:
        self.halt()
        with self._lock:
            self.over = True
            self.version += 1

    def since(self, version: int) -> dict:
        """version 以后变过的几块（整块给）；first = 留着的最早一块，更早的已经丢了。"""
        with self._lock:
            now = self._clock()
            rows = [{**{k: v for k, v in b.items() if k not in ("v", "at")}, "out": clean(b["out"]), "text": clean(b["text"]),
                     "secs": b["secs"] or round(now - b["at"], 1)} for b in self._blocks if b["v"] > version]
            return {"v": self.version, "over": self.over, "first": self._blocks[0]["id"] if self._blocks else 0, "blocks": rows}
