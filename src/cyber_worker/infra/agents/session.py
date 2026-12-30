"""和一个智能体的一次会话：在一个文件夹里，一件接一件地派活（它记得前面聊过的）。"""

from __future__ import annotations

import base64
import threading
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from cyber_worker.engine import command_words
from cyber_worker.engine.ports.agents import AgentUnavailable, AskOption, FileChange, PermissionAsk, ToolStep
from cyber_worker.infra.agents.changes import ChangeStore, Snapshot, compare
from cyber_worker.infra.agents.client import AUTH_REQUIRED, AcpClient, RpcError
from cyber_worker.infra.agents.edits import Piece, change_of, numbered, pieces_of
from cyber_worker.infra.agents.terminal import Terminal

NEW_WAIT = 90.0
STATES = {"completed": "done", "failed": "failed"}
TEXT_GAP = "\n\n"
IMAGE_TYPES = ((b"\x89PNG", "image/png"), (b"\xff\xd8", "image/jpeg"), (b"GIF8", "image/gif"), (b"RIFF", "image/webp"))


def blocks(text: str, images: Sequence[bytes] = ()) -> list[dict]:
    """一句话和几张图，写成 ACP 的 prompt。"""
    out: list[dict] = [{"type": "text", "text": text}]
    for data in images:
        kind = next((t for head, t in IMAGE_TYPES if data.startswith(head)), "image/jpeg")
        out.append({"type": "image", "mimeType": kind, "data": base64.b64encode(data).decode()})
    return out


def option_of(options: list[dict], category: str) -> dict | None:
    """会话设置里的这一类（model / mode），展开分组。"""
    for o in options:
        if o.get("category") == category or o.get("id") == category:
            flat: list[dict] = []
            for x in o.get("options") or []:
                flat += x.get("options") or [] if "options" in x else [x]
            return {**o, "options": flat}
    return None


def merge(step: ToolStep, u: dict) -> None:
    """tool_call / tool_call_update 里带了什么就更新什么。"""
    step.kind = str(u.get("kind") or step.kind)
    step.title = str(u.get("title") or step.title)
    step.state = STATES.get(str(u.get("status") or ""), step.state)
    raw = u.get("rawInput")
    if isinstance(raw, dict):
        command = raw.get("command")
        if isinstance(command, list):
            command = " ".join(map(str, command))
        step.command = command_words.bare(str(command or step.command))
        step.note = str(raw.get("description") or step.note)
    paths = [str(x.get("path") or "") for x in u.get("locations") or [] if isinstance(x, dict)]
    emptied = []
    for c in u.get("content") or []:
        if isinstance(c, dict) and c.get("type") == "diff":
            paths.append(str(c.get("path") or ""))
            if c.get("oldText") and not c.get("newText"):
                emptied.append(paths[-1])
    if paths:
        step.paths = tuple(dict.fromkeys(p for p in (*step.paths, *paths) if p))
    if emptied:
        step.emptied = tuple(dict.fromkeys((*step.emptied, *emptied)))


class Turn:
    """派出去的一件活（engine.ports.agents.AgentTurn）。"""

    def __init__(self, session: Session, before: Snapshot | None, store: ChangeStore) -> None:
        self.log_id = uuid.uuid4().hex[:12]
        self.terminal = Terminal()
        self._session, self._before, self._store = session, before, store
        self.version = 0
        self.steps: list[ToolStep] = []
        self.plan: list[tuple[str, str]] = []
        self.text = self.error = ""
        self.stopped = False
        self.asking: PermissionAsk | None = None
        self._asks: list[tuple[Any, PermissionAsk]] = []  # 可能同时来好几个，一个一个问
        self._lock = threading.RLock()
        self._over = threading.Event()
        self._changed: tuple[str, list[FileChange]] | None = None
        self._pieces: dict[tuple[str, str], tuple[list[Piece], bool]] = {}  # 算过的改动：同样的不再算
        self._next = ""  # 停下手上的以后，接着要交给它的话
        self._broken = False  # 说到一半去干别的了：下一段话另起

    def done(self) -> bool:
        return self._over.is_set()

    def _bump(self) -> None:
        self.version += 1

    def update(self, u: dict) -> None:
        kind = u.get("sessionUpdate")
        with self._lock:
            if kind == "agent_message_chunk":
                said = str((u.get("content") or {}).get("text") or "")
                if self._broken and self.text and said:
                    self.text += TEXT_GAP
                self._broken = self._broken and not said
                self.text += said
                if said:
                    self.terminal.say(said)
                return
            if kind == "plan":
                self.plan = [(str(e.get("content") or ""), str(e.get("status") or "pending")) for e in u.get("entries") or []]
            elif kind in ("tool_call", "tool_call_update"):
                self._broken = True
                step = self._step(str(u.get("toolCallId") or ""))
                merge(step, u)
                self._edits(step, u)
                self.terminal.step(step, u)
            else:
                return
            self._bump()

    def _edits(self, step: ToolStep, u: dict) -> None:
        """它带来的改动算成一行行；改完以后再给的更准，对不上位置的不盖掉已经有行号的。"""
        folder, done = self._session.folder if self._session is not None else None, step.state == "done"
        for path, pieces in pieces_of(u).items():
            if self._pieces.get((step.id, path)) == (pieces, done):
                continue
            self._pieces[step.id, path] = (pieces, done)
            got, had = change_of(path, pieces, done, folder), step.edits.get(path)
            if had is None or numbered(got) or not numbered(had):
                step.edits[path] = got

    def _step(self, sid: str) -> ToolStep:
        step = next((s for s in self.steps if s.id == sid), None)
        if step is None:
            step = ToolStep(sid)
            self.steps.append(step)
        return step

    def permission(self, rid: Any, params: dict) -> None:
        call = params.get("toolCall") or {}
        with self._lock:
            step = self._step(str(call.get("toolCallId") or ""))
            merge(step, call)
            self._edits(step, call)
            self.terminal.step(step, call, asking=True)
            options = tuple(AskOption(str(o.get("optionId") or ""), str(o.get("name") or ""), str(o.get("kind") or ""))
                            for o in params.get("options") or [])
            self._asks.append((rid, PermissionAsk(step, options)))
            self.asking = self._asks[0][1]
            self._bump()

    def answer(self, option: str | None) -> None:
        with self._lock:
            if not self._asks:
                return
            rid, _ = self._asks.pop(0)
            self.asking = self._asks[0][1] if self._asks else None
            self._bump()
        outcome = {"outcome": "selected", "optionId": option} if option else {"outcome": "cancelled"}
        self._session.client.reply(rid, {"outcome": outcome})

    def redirect(self, words: str) -> None:
        self._next = words
        self._halt()

    def next_words(self) -> str:
        """停下来以后要接着交给它的话，取走就清掉；用户让它停了就没有。"""
        with self._lock:
            words, self._next = self._next, ""
            if self.stopped or not words:
                return ""
            for s in self.steps:  # 停在半路的几步不会再有下文
                s.state = "failed" if s.state == "run" else s.state
            self.text, self._broken = "", False  # 停下之前说的半截话不算回答
            self._asks, self.asking = [], None
            self.terminal.halt()
            self._bump()
            return words

    def cancel(self) -> None:
        self.stopped = True
        self._halt()

    def _halt(self) -> None:
        while self.asking is not None:
            self.answer(None)
        self._session.cancel()

    def finish(self, reply: dict | None, error: Exception | None) -> None:
        with self._lock:
            if isinstance(error, RpcError):
                self.error = str(error.data.get("message") if isinstance(error.data, dict) and error.data.get("message")
                                 else error)
            elif error is not None:
                self.error = str(error)
            elif (reply or {}).get("stopReason") == "cancelled":
                self.stopped = True
            elif (reply or {}).get("stopReason") == "refusal":
                self.error = "它不肯做这件事"
            self._asks, self.asking = [], None
            self._bump()
        self.terminal.close()
        self._over.set()

    def changes(self) -> tuple[str, list[FileChange]]:
        if self._changed is None:
            if self._before is None:
                return "", []
            after = Snapshot(self._before.folder)
            rows = compare(self._before, after)
            self._changed = (self._store.save(self._before, after, rows) if rows else "", rows)
            self._before = None  # 内容已经存好了，内存还回去
        return self._changed


class Session:
    def __init__(self, cmd: list[str], env: dict[str, str], folder: Path, log: Path, store: ChangeStore, version: str) -> None:
        self.folder, self._store = folder, store
        self.turn: Turn | None = None
        self.used = time.monotonic()
        self.id = ""
        self.options: list[dict] = []
        self.auth: list[dict] = []
        self.client = AcpClient(cmd, folder, env, log, self._notify, self._request)
        try:
            self.auth = list(self.client.initialize("cyber-worker", version).get("authMethods") or [])
        except BaseException:
            self.client.close()
            raise

    def open(self, earlier: str = "") -> None:
        """开一次会话，earlier = 接着以前那次聊（接不上就开新的）；没登录抛 RpcError（AUTH_REQUIRED）。"""
        if earlier and self._resume(earlier):
            return
        got = self.client.call("session/new", {"cwd": str(self.folder), "mcpServers": []}, NEW_WAIT)
        self.id = str(got.get("sessionId") or "")
        self._take(got)

    def _able(self, name: str) -> dict:
        return (self.client.info.get("agentCapabilities") or {}).get(name) or {}

    def sees_images(self) -> bool:
        return bool(self._able("promptCapabilities").get("image"))

    def _resume(self, earlier: str) -> bool:
        if self._able("sessionCapabilities").get("resume") is None:
            return False
        try:
            got = self.client.call("session/resume", {"sessionId": earlier, "cwd": str(self.folder), "mcpServers": []}, NEW_WAIT)
        except RpcError as e:
            if e.code == AUTH_REQUIRED:
                raise
            return False  # 那次聊天已经没了
        self._take(got)
        if option_of(self.options, "mode") is None:  # 看不出能不能切到会请示的模式：不接，开新的
            return False
        self.id = earlier
        return True

    def _take(self, got: dict) -> None:
        self.options = list(got.get("configOptions") or [])
        if not any(o.get("category") == "mode" for o in self.options) and (modes := got.get("modes")):
            known = [{"value": m.get("id"), "name": m.get("name")} for m in modes.get("availableModes") or []]
            self.options.append({"id": "", "category": "mode", "currentValue": modes.get("currentModeId"), "options": known})

    def choose(self, category: str, value: str) -> bool:
        """改会话设置；没有这一项或这个值就不动，返回 False。"""
        have = option_of(self.options, category)
        if not value or have is None or value not in [o.get("value") for o in have["options"]]:
            return False
        if have.get("currentValue") == value:
            return True
        if have.get("id"):
            got = self.client.call("session/set_config_option", {"sessionId": self.id, "configId": have["id"], "value": value})
            self.options = list(got.get("configOptions") or self.options)
        else:
            self.client.call("session/set_mode", {"sessionId": self.id, "modeId": value})
            next(o for o in self.options if o.get("category") == category)["currentValue"] = value
        return True

    def prompt(self, text: str, images: Sequence[bytes] = ()) -> Turn:
        turn = self.turn = Turn(self, Snapshot(self.folder), self._store)
        first = self.client.ask("session/prompt", {"sessionId": self.id, "prompt": blocks(text, images)})

        def wait() -> None:
            reply = first
            while True:
                reply.ready.wait()
                self.used = time.monotonic()
                words = turn.next_words()
                if not words or reply.error is not None:
                    return turn.finish(reply.result, reply.error)
                try:
                    reply = self.client.ask("session/prompt", {"sessionId": self.id, "prompt": blocks(words)})
                except AgentUnavailable as e:
                    return turn.finish(None, e)

        threading.Thread(target=wait, name="acp-turn", daemon=True).start()
        return turn

    def cancel(self) -> None:
        try:
            self.client.notify("session/cancel", {"sessionId": self.id})
        except AgentUnavailable:
            pass

    def _notify(self, method: str, params: dict) -> None:
        if method != "session/update":
            return
        u = params.get("update") or {}
        if u.get("sessionUpdate") == "config_option_update":
            self.options = list(u.get("configOptions") or self.options)
        elif self.turn is not None and not self.turn.done():
            self.turn.update(u)

    def _request(self, rid: Any, method: str, params: dict) -> None:
        if method == "session/request_permission" and self.turn is not None and not self.turn.done():
            self.turn.permission(rid, params)
        elif method == "session/request_permission":
            self.client.reply(rid, {"outcome": {"outcome": "cancelled"}})
        else:
            self.client.refuse(rid)

    def close(self) -> None:
        self.client.close()
