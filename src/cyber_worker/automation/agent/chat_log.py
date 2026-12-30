"""聊天记录落盘（session persistence）：助手窗里的记录、模型记得的最近几轮、正在做的事，重启后接着用。

库里存全部记录；内存里只放最近的一段（给助手自己查），更早的页面往上翻时一页一页从库里取。
程序里用的时间是启动以来的秒数（monotonic），重启后从头算：库里存真实时间（epoch），读回来时换算，先后和间隔不变。
上次正做到一半的事（重启打断了）读回来时变成助手的一句话，告诉你哪件没做完。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterable
from pathlib import Path

from cyber_worker.engine.ports.transcript import Entry, TranscriptStore

log = logging.getLogger(__name__)

RECENT = 200  # 内存里放最近多少条
PAGE = 30  # 页面一次取多少条
PAGE_MAX = 100

CUT_OFF = "上次「{text}」做到一半，程序重启打断了，没做完。要接着做就跟我再说一声。"
CUT_CHAT = "刚才程序重启了一下，「{text}」还没来得及回你，再说一遍我就接着聊。"  # 只是在想怎么回一句，不是在办事


def cut_off(text: str, task: bool = True) -> str:
    """重启打断了、不会自动接着做的那件：告诉你的那句。"""
    return (CUT_OFF if task else CUT_CHAT).format(text=text[:40] + ("…" if len(text) > 40 else ""))


def stamped(entry: dict, at: float | None = None) -> dict:
    """给一条记录配上编号、程序里的时间（at）和真实时间（when）。"""
    now = time.monotonic()
    at = now if at is None else at
    return {**entry, "id": entry.get("id") or uuid.uuid4().hex, "at": at, "when": time.time() - (now - at)}


def _pack(e: dict) -> Entry:
    data = {k: v for k, v in e.items() if k not in ("id", "at", "when", "end")}
    if "end" in e:  # 做完的时候：存成说话以后多少秒
        data["took"] = e["end"] - e["at"]
    return Entry(e["id"], e["when"], json.dumps(data, ensure_ascii=False, default=str))


def _unpack(x: Entry) -> dict:
    data = json.loads(x.data)
    at = time.monotonic() - (time.time() - x.at)
    took = data.pop("took", None)
    return {**data, "id": x.id, "at": at, "when": x.at, **({"end": at + took} if took is not None else {})}


class ChatLog:
    def __init__(self, store: TranscriptStore, old_file: Path | None = None):
        """old_file：以前存聊天记录的那个 JSON 文件，搬进库里以后删掉。"""
        self.store = store
        self.old_file = old_file
        self._lock = threading.Lock()  # 几个帮手同时做完：一个一个写
        self._saved: dict[str, Entry] = {}  # 已经写进库的样子：只写变了的

    def save(self, transcript: list[dict], history: list[tuple[str, str]], active: list[dict]) -> None:
        with self._lock:
            try:
                now = {e["id"]: _pack(e) for e in transcript}
                self.store.put([x for k, x in now.items() if self._saved.get(k) != x],
                               json.dumps({"history": [list(x) for x in history], "active": active}, ensure_ascii=False))
                self._saved = now
            except (sqlite3.Error, OSError, TypeError, ValueError) as e:  # 写不了只少了落盘，聊天照常
                log.warning("聊天记录没存上：%s", e)

    def active(self) -> set[str]:
        """上次关掉时正在做的几件的编号。"""
        try:
            return {str(a["id"]) for a in json.loads(self.store.state() or "{}").get("active") or []}
        except (ValueError, KeyError, TypeError, AttributeError):
            return set()

    def load(self, resuming: Iterable[str] = ()) -> tuple[list[dict], list[tuple[str, str]]]:
        """读回来：(最近的记录, 最近几轮)。打断的事变成一句提醒放在最后（resuming 里的要接着做，不提醒）。
        上次清空的不能再撤销，这时删掉。"""
        self._import_old()
        self.store.purge()
        transcript = [_unpack(x) for x in self.store.page(limit=RECENT)]
        try:
            state = json.loads(self.store.state() or "{}")
        except ValueError:
            state = {}
        history = [(str(x[0]), str(x[1])) for x in state.get("history") or [] if isinstance(x, list) and len(x) == 2]
        for a in state.get("active") or []:  # 重启时正在做的：说一句哪件没做完，模型也记得
            text = str((a or {}).get("text") or "").strip()
            if text and str(a.get("id") or "") not in resuming:
                said = cut_off(text, bool(a.get("task", True)))
                transcript.append(stamped({"kind": "reach", "text": said}))
                history.append(("", said))
        return transcript, history

    def page(self, before: str, limit: int) -> tuple[list[dict], bool]:
        """before 那条之前的一页，早的在前；还有没有更早的。"""
        got = self.store.page(before, limit + 1)
        return [_unpack(x) for x in got[-limit:]], len(got) > limit

    def firsts(self, skip: str = "") -> list[tuple[str, float]]:
        return self.store.firsts(skip)

    def containing(self, text: str) -> list[dict]:
        return [_unpack(x) for x in self.store.containing(json.dumps(text, ensure_ascii=False)[1:-1])]

    def rewrite(self, entries: list[dict]) -> None:
        """改已经存着的几条（内存里没有的那些）。"""
        self.store.put([_pack(e) for e in entries])

    def clear(self) -> None:
        self.store.clear()

    def undo_clear(self) -> None:
        self.store.undo_clear()

    def _import_old(self) -> None:
        """以前存在一个 JSON 文件里：搬进库里。文件里记的是上次开机以来的秒数，按文件最后改动的时间换成真实时间。"""
        f = self.old_file
        if f is None or not f.exists():
            return
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            base = f.stat().st_mtime - float(data.get("mono") or 0)
            entries = []
            for e in data.get("transcript") or []:
                at = float(e.get("at") or 0)
                entries.append(_pack({**e, "id": uuid.uuid4().hex, "at": at, "when": base + at}))
            self.store.put(entries, json.dumps({k: data.get(k) or [] for k in ("history", "active")}, ensure_ascii=False))
        except (OSError, ValueError, TypeError, AttributeError) as e:
            log.warning("以前的聊天记录没读出来：%s", e)
            return
        f.unlink()
