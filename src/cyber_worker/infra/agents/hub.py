"""接上的全部智能体：装、登录、设置（agents.json）、会话，给设置页的状态和给助手派活的入口。"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from cyber_worker.engine import agent_policy
from cyber_worker.engine.ports.agents import AgentInfo, AgentUnavailable
from cyber_worker.infra.agents import catalog, outside
from cyber_worker.infra.agents.changes import ChangeStore
from cyber_worker.infra.agents.client import AUTH_REQUIRED, RpcError
from cyber_worker.infra.agents.session import Session, Turn, option_of
from cyber_worker.infra.agents.terminal import Terminal
from cyber_worker.infra.mcp.link import search_path

IDLE = 900.0       # 会话闲着多久就关，不一直占内存；再说话时按编号接上
RESUME = 24 * 3600.0  # 隔这么久以内、同一个文件夹，接着上次的聊
SESSIONS_KEPT = 10
LOGIN_WAIT = 300.0
RECENT = 5
TERMS_KEPT = 20    # 最近几件活的过程留着，能往回翻
OWN_KEYS = ("CLAUDECODE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")  # 用它自己登录的账号，不用本软件的密钥
NOT_LOGIN = ("api", "key", "gateway", "vertex", "console")  # 要填密钥、另外付费的登录方式不自动选


def usable(mine: dict) -> bool:
    """装好了，也试过能开会话（登录着）。"""
    return bool(mine.get("cmd")) and mine.get("login") is False


class AgentHub:
    def __init__(self, root: Path, node_root: Path, version: str = "1.0.0", on_change: Callable[[], None] | None = None) -> None:
        root, node_root = root.resolve(), node_root.resolve()  # 协议只认完整路径
        self.root, self.node_root, self.version = root, node_root, version
        self.on_change = on_change
        self.store = ChangeStore(root / "changes")
        self._path = root / "agents.json"
        self._lock = threading.RLock()
        self._sessions: dict[str, Session] = {}
        self._terms: dict[str, Terminal] = {}  # 最近几件活的过程，给直播窗里的「终端」
        self._busy: dict[str, str] = {}    # 正在做的：装 / 登录 / 查
        self._errors: dict[str, str] = {}
        try:
            self.data: dict = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("agents", {})
        self.data.setdefault("recent", [])
        self.data.setdefault("sessions", {})  # 智能体 → 最近聊过的几次 [{id, folder, at}]，新的在前

    # ---------- 存 ----------

    def _save(self) -> None:
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self._path)

    def _changed(self) -> None:
        if self.on_change:
            self.on_change()

    def _mine(self, key: str) -> dict:
        got = self.data["agents"].get(key)
        if not got or not got.get("cmd"):
            raise AgentUnavailable(f"{self._entry(key).title} 还没安装：去 设置 › 智能体 安装")
        return got

    @staticmethod
    def _entry(key: str) -> catalog.Entry:
        entry = catalog.find(key)
        if entry is None:
            raise AgentUnavailable("没有这个智能体")
        return entry

    # ---------- 设置页 ----------

    def status(self) -> list[dict]:
        chosen = self.default()
        out = []
        for e in catalog.CATALOG:
            mine = self.data["agents"].get(e.key) or {}
            rest = "ok" if usable(mine) else "login" if mine.get("cmd") and mine.get("login") else "no"
            state = self._busy.get(e.key) or rest
            out.append({"key": e.key, "title": e.title, "icon": e.icon, "state": state, "error": self._errors.get(e.key, ""),
                        "default": e.key == chosen, "model": mine.get("model") or "", "models": mine.get("models") or [],
                        "ask": self.policy(e.key)})
        return out

    def default(self) -> str:
        ok = [i for i, a in self.data["agents"].items() if usable(a)]
        chosen = str(self.data.get("default") or "")
        return chosen if chosen in ok else next((e.key for e in catalog.CATALOG if e.key in ok), "")

    def set(self, key: str, **values) -> dict:
        """改设置（model / ask / default），回改之前的。"""
        mine = self._mine(key)
        before = {k: self.data.get("default") or "" if k == "default" else mine.get(k) or "" for k in values}
        if values.get("ask") and values["ask"] not in agent_policy.POLICIES:
            raise ValueError("没有这个选项")
        if values.get("model") and values["model"] not in [m["id"] for m in mine.get("models") or []]:
            raise ValueError("它没有这个模型")
        with self._lock:
            for k, v in values.items():
                if k == "default":
                    self.data["default"] = v
                else:
                    mine[k] = v
            self._save()
        self._changed()
        return before

    def _background(self, key: str, state: str, work: Callable[[], None]) -> None:
        with self._lock:
            if key in self._busy:
                return
            self._busy[key] = state
            self._errors.pop(key, None)

        def go() -> None:
            try:
                work()
            except AgentUnavailable as e:
                self._errors[key] = str(e)
            except RpcError as e:
                self._errors[key] = f"已安装，但没能启动：{str(e)[:160]}。再试一次"
            except (OSError, LookupError, ValueError, subprocess.SubprocessError) as e:
                self._errors[key] = f"没成：{str(e)[:160] or '不知道为什么'}。检查网络，再试一次"
            finally:
                self._busy.pop(key, None)
                self._changed()

        threading.Thread(target=go, name=f"agent-{key}", daemon=True).start()
        self._changed()

    def install(self, key: str) -> None:
        entry = self._entry(key)

        def work() -> None:
            got = catalog.install(entry, self.root / key, self.node_root)
            with self._lock:
                self.data["agents"][key] = {**(self.data["agents"].get(key) or {}), **got}
                self._save()
            self._check(key)

        self._background(key, "installing", work)

    def remove(self, key: str) -> None:
        """卸掉：程序删掉，设置留着，它自己的登录和聊天记录不动。"""
        self._mine(key)
        self._drop(key)
        shutil.rmtree(self.root / key, ignore_errors=True)
        with self._lock:
            self.data["agents"][key].pop("cmd", None)
            self._save()
        self._changed()

    def _env(self, mine: dict) -> dict[str, str]:
        node_dir = str((self.node_root / "current" / ("" if sys.platform == "win32" else "bin")).resolve())
        env = {k: v for k, v in os.environ.items() if k not in OWN_KEYS}
        return {**env, **(mine.get("env") or {}), "PATH": search_path((node_dir,))}

    def _open(self, key: str, folder: Path) -> Session:
        mine = self._mine(key)
        return Session(list(mine["cmd"]), self._env(mine), folder, self.root / "logs" / f"{key}.log", self.store, self.version)

    def _learn(self, key: str, s: Session, login: bool) -> None:
        """记下登录没有、有哪些模型。"""
        mine = self.data["agents"][key]
        mine["login"] = login
        if model := option_of(s.options, "model"):
            mine["models"] = [{"id": str(o.get("value")), "name": str(o.get("name") or o.get("value"))} for o in model["options"]]
        self._save()

    def _check(self, key: str) -> bool:
        """开一次会话试试：能用、要登录。"""
        home = self.root / "check"
        home.mkdir(parents=True, exist_ok=True)
        s = self._open(key, home)
        try:
            return self._try_open(key, s)
        finally:
            s.close()

    def _try_open(self, key: str, s: Session, earlier: str = "") -> bool:
        try:
            s.open(earlier)
        except RpcError as e:
            if e.code != AUTH_REQUIRED:
                raise
            self._learn(key, s, True)
            return False
        self._learn(key, s, False)
        return True

    def login(self, key: str) -> None:
        """登录是用户自己来：打开它的登录网页，或开一个终端窗口走它自己的登录。"""
        self._mine(key)
        self._drop(key)

        def work() -> None:
            home = self.root / "check"
            home.mkdir(parents=True, exist_ok=True)
            s = self._open(key, home)
            try:
                if self._try_open(key, s):
                    return
                ways = [m for m in s.auth if not any(w in str(m.get("id")).lower() for w in NOT_LOGIN)
                        and m.get("type") != "env_var"]
                if not ways:
                    raise AgentUnavailable("它没有能直接登录的办法：在终端里打开它登录，再回来点「登录」")
                way = ways[0]
                if way.get("type") == "terminal":
                    self._terminal([*self._mine(key)["cmd"], *map(str, way.get("args") or [])], way.get("env") or {})
                else:
                    s.client.call("authenticate", {"methodId": way["id"]}, LOGIN_WAIT)
                    self._try_open(key, s)
                    return
            finally:
                s.close()
            end = time.monotonic() + LOGIN_WAIT
            while time.monotonic() < end:
                time.sleep(5)
                if self._check(key):
                    return

        self._background(key, "signing", work)

    def _terminal(self, cmd: list[str], env: dict) -> None:
        if sys.platform == "win32":
            subprocess.Popen(cmd, env={**os.environ, **env}, creationflags=subprocess.CREATE_NEW_CONSOLE)  # type: ignore[attr-defined]
            return
        script = self.root / "login.command"
        sets = "".join(f"export {k}={shlex.quote(str(v))}\n" for k, v in env.items())
        script.write_text(f"#!/bin/zsh\nclear\n{sets}{shlex.join(cmd)}\n", encoding="utf-8")
        script.chmod(0o700)
        subprocess.run(["open", str(script)], check=True, timeout=20)

    # ---------- 助手派活 ----------

    def ready(self) -> list[AgentInfo]:
        chosen = self.default()
        rows = [AgentInfo(e.key, e.title, e.icon, e.key == chosen) for e in catalog.CATALOG
                if usable(self.data["agents"].get(e.key) or {})]
        return sorted(rows, key=lambda a: not a.default)

    def policy(self, key: str) -> str:
        return (self.data["agents"].get(key) or {}).get("ask") or agent_policy.NONE

    def recent(self) -> list[str]:
        return [p for p in self.data["recent"] if Path(p).is_dir()]

    def terminal(self, log_id: str, since: int) -> dict | None:
        """一件活的过程，since 以后变过的；太久以前的、重启以前的没有了 = None。"""
        term = self._terms.get(log_id)
        return term.since(since) if term is not None else None

    def current(self, key: str) -> Turn | None:
        s = self._sessions.get(key)
        return s.turn if s is not None else None

    def _earlier(self, key: str) -> list[dict]:
        """还接得上的几次，新的在前。"""
        return [x for x in self.data["sessions"].get(key) or [] if time.time() - x["at"] < RESUME]

    def last_folder(self, key: str) -> Path | None:
        s = self._sessions.get(key)
        if s is not None:
            return s.folder
        return next((Path(x["folder"]) for x in self._earlier(key) if Path(x["folder"]).is_dir()), None)

    def start(self, key: str, folder: Path, task: str, fresh: bool = False, images: Sequence[bytes] = ()) -> Turn:
        entry, mine = self._entry(key), self._mine(key)
        self._sweep()
        s = self._sessions.get(key)
        if s is not None and s.turn is not None and not s.turn.done():
            raise AgentUnavailable(f"{entry.title} 手上还有活没干完：先等它，或者让它停")
        if s is None or fresh or s.folder != folder or not s.client.alive():
            self._drop(key)
            s = self._open(key, folder)
            earlier = "" if fresh else next((x["id"] for x in self._earlier(key) if x["folder"] == str(folder)), "")
            try:
                if not self._try_open(key, s, earlier):
                    self._changed()
                    raise AgentUnavailable(f"{entry.title} 要先登录：去 设置 › 智能体 点「登录」")
            except RpcError as e:
                s.close()
                raise AgentUnavailable(f"{entry.title} 开不了头：{str(e)[:160]}") from e
            except BaseException:
                s.close()
                raise
            self._sessions[key] = s
        try:
            if option_of(s.options, "mode") is not None and not s.choose("mode", entry.careful):
                raise AgentUnavailable(f"{entry.title} 换了版本，没法让它删东西前先问，先不派给它：换一个智能体")
            if mine.get("model"):
                s.choose("model", mine["model"])
        except RpcError as e:
            self._drop(key)
            raise AgentUnavailable(f"{entry.title} 开不了头：{str(e)[:160]}") from e
        if images and not s.sees_images():
            raise AgentUnavailable(f"{entry.title} 看不了图片：把图里的内容写进 task 再派")
        turn = s.prompt(task, images)
        self._terms[turn.log_id] = turn.terminal
        for old in list(self._terms)[:-TERMS_KEPT]:
            del self._terms[old]
        with self._lock:
            self.data["recent"] = [str(folder), *(p for p in self.data["recent"] if p != str(folder))][:RECENT]
            rest = [x for x in self.data["sessions"].get(key) or [] if x["folder"] != str(folder)]
            self.data["sessions"][key] = [{"id": s.id, "folder": str(folder), "at": time.time()}, *rest][:SESSIONS_KEPT]
            self._save()
        return turn

    def reopen_id(self, key: str) -> str:
        """这次会话能不能用原版程序在终端里接着：能就是会话编号，不能是空的。"""
        s = self._sessions.get(key)
        return s.id if s is not None and outside.command_of(key, s.id, self.root / key) else ""

    def open_outside(self, key: str, session: str = "") -> str:
        """在终端里接着一次会话（空 = 最近那次），回是哪个文件夹。我们这边的会话先关掉：两边同时写会乱。"""
        entry = self._entry(key)
        row = next((x for x in self.data["sessions"].get(key) or [] if session in ("", x["id"])), None)
        if row is None or not (folder := Path(row["folder"])).is_dir():
            raise AgentUnavailable(f"这次和 {entry.title} 的对话太久了，接不上了：再派一次活，做完就能打开")
        cmd = outside.command_of(key, row["id"], self.root / key)
        if cmd is None:
            raise AgentUnavailable(f"{entry.title} 还不能在终端里接着聊")
        turn = self.current(key)
        if turn is not None and not turn.done():
            raise AgentUnavailable(f"{entry.title} 还在干活：等它干完，或者先让它停")
        self._drop(key)
        try:
            outside.open_in(folder, cmd, self.root / "resume.command")
        except (OSError, subprocess.SubprocessError) as e:
            raise AgentUnavailable("终端没打开，再点一次试试") from e
        return folder.name

    def _drop(self, key: str) -> None:
        if s := self._sessions.pop(key, None):
            s.close()

    def _sweep(self) -> None:
        for key, s in list(self._sessions.items()):
            if (s.turn is None or s.turn.done()) and time.monotonic() - s.used > IDLE:
                self._drop(key)

    def close(self) -> None:
        for key in list(self._sessions):
            self._drop(key)
