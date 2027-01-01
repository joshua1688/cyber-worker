"""断点续做（checkpoint / resume）：一件事每走一步存一份，工作室重启后从那一步接着做。

只接着做从头到尾都用「能放心重做」的工具的事（traits.resumable：查资料、下载、视频分析……）。
在屏幕上动过手、发过东西、改过设置的不自动接：窗口可能变了，发没发出去说不准，照旧告诉用户断在哪件。
做完、停下时先删存的那份再把结果发出去：宁可少接一次，不把做完的事又做一遍。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import date
from typing import Any

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.chat_log import cut_off
from cyber_worker.automation.agent.state import Run, Step
from cyber_worker.engine import cite
from cyber_worker.engine.evidence import Fact
from cyber_worker.engine.planner.tools import traits
from cyber_worker.engine.ports.checkpoint import CheckpointStore

log = logging.getLogger(__name__)

VERSION = 1
MAX_AGE = 12 * 3600.0  # 断了这么久（秒）就不自动接：用户多半不等这件了
MAX_RESTARTS = 2  # 同一件事最多自动接几次：一做就把程序弄崩的事不会没完没了地重来
RESUMED = "程序中途重启过，上面这些是重启前做好的，不用重做，接着往下做"
LOST_JOBS = "重启时正在跑的后台任务停了，没有做完：{jobs}。还需要的话用同样的参数再开始一次（下载会接着下，不从头下）"
LOST_TOOL = "重启打断了 {tool}（{args}），没有结果，需要就再做一次"
_COPIED = ("text", "objective", "task_title", "objective_n", "intent", "hunch", "careful", "source", "shown", "unattended",
           "said", "retro", "parts", "choices", "facts_refused", "asks")


def resumable(run: Run, tool: str = "") -> bool:
    """这件事重启后能不能自动接着做：用过的每个工具（和正要用的 tool）都能放心重做，也不是去发布、点名跑工作流这类。"""
    if run.one_off or run.post or run.review_item or run.workflow or run.chat is not None or run.taken:
        return False
    used = {str(a.get("tool") or "") for a in run.asks} | {tool}
    return all(traits.of(t).resumable for t in used if t)


def pack(run: Run, st, jobs, pending: tuple[str, dict] | None = None) -> dict:
    """这件事现在的样子（能写成 JSON）。没下完的文件卡片不带：重新下的时候会有新的一张。"""
    return {
        "v": VERSION, **{k: getattr(run, k) for k in _COPIED},
        "done": list(run.trace), "retro_at": run.retro_at, "viewed": list(st.viewed), "steers": list(st.steers),
        "asked": list(st.asked), "once": sorted(st.once), "results": list(run.results.texts),
        "sources": [{**asdict(s), "published": s.published and s.published.isoformat()} for s in run.sources.items],
        "facts": [asdict(f) for f in run.facts],
        "cards": [c for c in run.cards if c is not run.files],
        "steps": [{"name": s.name, "think": s.think, "failed": s.failed, "sec": s.sec} for s in run.steps],
        "jobs": [j.title for j in jobs], "pending": list(pending) if pending else None,
    }


def _source(kept: dict) -> cite.Source:
    day = kept.get("published")
    return cite.Source(**{**kept, "published": date.fromisoformat(day) if day else None})


def unpack(run: Run, data: dict) -> None:
    """把存的那份放回这件事上，并告诉模型断在哪。"""
    for k in _COPIED:
        if k in data:
            setattr(run, k, data[k])
    run.trace = [str(x) for x in data.get("done") or []]
    run.retro_at = int(data.get("retro_at") or 0)
    run.sources = cite.Sources([_source(s) for s in data.get("sources") or []])
    run.facts = [Fact(**f) for f in data.get("facts") or []]
    for text in data.get("results") or []:
        run.results.keep(text)
    run.cards = list(data.get("cards") or [])
    run.steps = [Step(s["name"], s["think"], failed=bool(s["failed"]), sec=s["sec"] or 0.0) for s in data.get("steps") or []]
    run.task = True
    run.resumed = data
    run.trace.append(RESUMED)
    if jobs := data.get("jobs"):
        run.trace.append(LOST_JOBS.format(jobs="、".join(jobs)))
    elif pending := data.get("pending"):
        args = json.dumps(pending[1], ensure_ascii=False)
        run.trace.append(LOST_TOOL.format(tool=pending[0], args=args))


class Checkpoints:
    """LiveRunner 的一部分（mixin）：存做到哪、删、启动后接着做。"""

    checkpoints: CheckpointStore | None = None  # None = 不存（重启后只说断在哪件）
    # (run_id) → (机器人, 会话) 或 None：从聊天软件派来的，接着做完结果要发回那里
    origin_of: Callable[[str], tuple[str, str] | None] | None = None
    restore_origin: Callable[[str, str, str], None] | None = None  # (run_id, 机器人, 会话)
    _spawn: Callable[..., str]  # LiveRunner 的
    _w: Any
    _lock: threading.Lock
    _persona: str
    _keep: Callable[..., str]  # Transcript 的
    _points: dict[str, dict]  # 启动时认领的，等工作室都接好线再接着做
    _closing = False  # 工作室正在退出：后台活被收掉、这件事因此没做成，都不算数，存着的那份留给下次

    def _save_point(self, run: Run, st, pending: tuple[str, dict] | None = None) -> None:
        """存一份。不能自动接的、手上有你给的密码的：连以前存的也删掉。"""
        if self.checkpoints is None or self._closing:
            return
        if self._w.secrets or not resumable(run, pending[0] if pending else ""):
            self._drop_point(run)
            return
        try:
            with self._lock:
                data = pack(run, st, [j for j in self._w.jobs.values() if j.status == "running"], pending)
                data.update(persona=self._persona, kind=self._w.kind, short=self._w.short, title=self._w.title,
                            restarts=run.restarts)
                if self.origin_of is not None:
                    data["origin"] = self.origin_of(run.id)
                text = json.dumps(data, ensure_ascii=False)
            self.checkpoints.put(run.id, time.time(), text)
            run.saved_point = True
        except (sqlite3.Error, OSError, TypeError, ValueError) as e:  # 存不了只是重启后接不上，这件事照常做
            log.warning("做到哪没存上：%s", e)

    def _drop_point(self, run: Run) -> None:
        if self.checkpoints is None or self._closing or not run.saved_point:
            return
        try:
            self.checkpoints.drop(run.id)
            run.saved_point = False
        except sqlite3.Error as e:
            log.warning("做到哪没删掉：%s", e)

    def stop_saving(self) -> None:
        """工作室要退出了：从现在起什么都不再写，正在做的事按最后存的那份留着。"""
        self._closing = True

    def _claim_points(self, active: set[str]) -> dict[str, dict]:
        """启动时：上次正做着的（active）里能接着做的，编号 → 存的那份。太久的、接过太多次的、坏的不接，都从库里删掉。"""
        good: dict[str, dict] = {}
        if self.checkpoints is None:
            return good
        for run_id, at, text in self.checkpoints.all():
            try:
                data = json.loads(text)
                ok = (run_id in active and data["v"] == VERSION and 0 <= time.time() - at <= MAX_AGE
                      and int(data.get("restarts") or 0) < MAX_RESTARTS)
            except (ValueError, KeyError, TypeError):
                ok = False
            if ok:
                good[run_id] = data
            else:
                self.checkpoints.drop(run_id)
        return good

    def resume_tasks(self) -> list[str]:
        """工作室都准备好了：上次断了的一件件接着做。返回接上的任务编号。"""
        points, self._points = self._points, {}
        begun = []
        for run_id, data in points.items():
            try:
                self._spawn(str(data["text"]), str(data.get("persona") or ""), kind=str(data.get("kind") or ""),
                            short=str(data.get("short") or ""), title=str(data.get("title") or ""), resumed=(run_id, data))
                begun.append(run_id)
            except (LiveError, KeyError, TypeError, ValueError) as e:
                log.warning("没接着做成 %s：%s", run_id, e)
                if self.checkpoints is not None:
                    self.checkpoints.drop(run_id)
                self._keep({"kind": "reach", "text": cut_off(str(data.get("text") or ""))})
        return begun
