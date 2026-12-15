"""接上的全部 MCP 服务器：读写 mcp.json、一个服务器一条连接、给设置页的状态、给助手的工具清单和调用。

工具的中文名字和说明（labels）第一次连上时请模型写一次（labeler），存进配置，以后不再问。"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from cyber_worker.engine.ports.mcp import McpUnavailable, ToolInfo, ToolOutcome
from cyber_worker.infra.mcp import catalog, config, paste
from cyber_worker.infra.mcp.link import ServerLink

ADD_WAIT = 25  # 加了以后等多久再回页面（连上了就能直接列出工具；npx 第一次下载更久，页面会自己刷新）

Labeler = Callable[[str, list[tuple[str, str]]], dict]  # (服务器名, [(工具名, 说明)]) → {工具名: [名字, 说明]}


class McpHub:
    def __init__(self, path: Path, log_dir: Path, labeler: Labeler | None = None,
                 on_change: Callable[[], None] | None = None, node_root: Path | None = None) -> None:
        self.path, self.log_dir = path, log_dir
        self.node_root = node_root  # 自动下的 Node.js 放这里（None = 不自动下）
        self.labeler = labeler
        self.on_change = on_change
        self._lock = threading.RLock()
        self.servers = config.load(path)
        self.links: dict[str, ServerLink] = {}
        self._labeling: set[str] = set()

    # ---------- 开、关 ----------

    def start(self) -> None:
        """工作室启动时：开着的都去连（各自一个线程，不挡启动）。"""
        for key, spec in list(self.servers.items()):
            if not spec.get("disabled"):
                self._connect(key)

    def close(self) -> None:
        for link in list(self.links.values()):
            link.stop()

    def _connect(self, key: str) -> ServerLink:
        with self._lock:
            if old := self.links.pop(key, None):
                old.stop()
            link = ServerLink(key, self.servers[key], self.log_dir, self._changed, self.node_root)
            self.links[key] = link
        link.start()
        return link

    def _changed(self, key: str) -> None:
        link = self.links.get(key)
        if link is not None and link.state == "ok":
            self._label_later(key, link)
        if self.on_change:
            self.on_change()

    def _save(self) -> None:
        config.save(self.path, self.servers)

    # ---------- 设置页 ----------

    def add_from_catalog(self, entry_id: str, values: dict) -> str:
        entry = catalog.find(entry_id)
        if entry is None:
            raise ValueError("没有这一项")
        spec = entry.spec(values)
        with self._lock:
            key = config.slug(entry.id, self.servers)
            self.servers[key] = spec
            self._save()
        self._connect(key).wait(ADD_WAIT)
        return key

    def add_pasted(self, text: str) -> list[str]:
        with self._lock:
            found = paste.parse(text, self.servers)
            for key, spec in found:
                self.servers[key] = spec
            self._save()
        links = [self._connect(key) for key, _ in found]
        for link in links:
            link.wait(ADD_WAIT)
        return [key for key, _ in found]

    def remove(self, key: str) -> dict:
        """删掉，回它原来的配置（撤销用）。"""
        with self._lock:
            spec = self.servers.pop(key, None)
            if spec is None:
                raise ValueError("没有这个 MCP")
            self._save()
            link = self.links.pop(key, None)
        if link:
            link.stop()
        if self.on_change:
            self.on_change()
        return spec

    def put_back(self, key: str, spec: dict) -> None:
        with self._lock:
            self.servers[key] = spec
            self._save()
        if not spec.get("disabled"):
            self._connect(key)
        elif self.on_change:
            self.on_change()

    def set_enabled(self, key: str, on: bool) -> None:
        with self._lock:
            spec = self._spec(key)
            spec["disabled"] = not on
            if on:
                spec.pop("disabled")
            self._save()
        if on:
            self._connect(key)
        else:
            if link := self.links.pop(key, None):
                link.stop()
            if self.on_change:
                self.on_change()

    def set_tool(self, key: str, tool: str, on: bool) -> None:
        with self._lock:
            spec = self._spec(key)
            off = [t for t in spec.get("disabledTools") or [] if t != tool] + ([] if on else [tool])
            spec["disabledTools"] = off
            if not off:
                spec.pop("disabledTools")
            self._save()
        if self.on_change:
            self.on_change()

    def retry(self, key: str) -> None:
        self._spec(key)
        self._connect(key).wait(ADD_WAIT)

    def _spec(self, key: str) -> dict:
        spec = self.servers.get(key)
        if spec is None:
            raise ValueError("没有这个 MCP")
        return spec

    def status(self) -> list[dict]:
        """给设置页：每个服务器的状态和工具（不带密钥）。"""
        out = []
        for key, spec in self.servers.items():
            link = self.links.get(key)
            state = "off" if spec.get("disabled") else link.state if link else "connecting"
            off = set(spec.get("disabledTools") or [])
            tools = [{**self._words(spec, t), "name": t.name, "read_only": read_only(t, spec), "on": t.name not in off}
                     for t in (link.tools if link and state == "ok" else [])]
            out.append({"key": key, "title": spec.get("title") or key, "icon": spec.get("icon") or "",
                        "catalog": spec.get("catalog") or "", "how": how(spec), "state": state,
                        "error": link.error if link and state == "error" else "", "on": not spec.get("disabled"),
                        "tools": tools})
        return out

    # ---------- 助手 ----------

    def tools(self) -> list[ToolInfo]:
        out = []
        for key, spec in list(self.servers.items()):
            link = self.links.get(key)
            if spec.get("disabled") or link is None or link.state != "ok":
                continue
            off = set(spec.get("disabledTools") or [])
            for t in link.tools:
                if t.name in off:
                    continue
                words = self._words(spec, t)
                out.append(ToolInfo(key, link.title, t.name, words["title"], words["desc"] or (t.description or ""),
                                    dict(t.input_schema or {}), read_only(t, spec)))
        return out

    def call(self, server: str, tool: str, args: dict, timeout: float = 120.0) -> ToolOutcome:
        spec = self.servers.get(server)
        link = self.links.get(server)
        if spec is None or link is None:
            raise McpUnavailable(f"没有接「{server}」这个 MCP")
        if spec.get("disabled") or tool in (spec.get("disabledTools") or []):
            raise McpUnavailable(f"「{link.title}」的「{tool}」在设置里关掉了")
        return link.call(tool, args, timeout)

    # ---------- 中文名字 ----------

    @staticmethod
    def _words(spec: dict, t) -> dict:
        got = (spec.get("labels") or {}).get(t.name)
        title = getattr(t, "title", None) or getattr(getattr(t, "annotations", None), "title", None) or t.name
        desc = (t.description or "").strip().split("\n")[0][:120]
        if isinstance(got, list) and len(got) == 2:
            return {"title": str(got[0]) or title, "desc": str(got[1]) or desc}
        return {"title": title, "desc": desc}

    def _label_later(self, key: str, link: ServerLink) -> None:
        spec = self.servers.get(key) or {}
        have = spec.get("labels") or {}
        todo = [(t.name, (t.description or "")[:300]) for t in link.tools if t.name not in have]
        if not todo or self.labeler is None or key in self._labeling:
            return
        self._labeling.add(key)

        def work():
            try:
                got = self.labeler(link.title, todo) or {}
            except Exception:  # noqa: BLE001 — 写不出中文名字就用原来的英文，不影响使用
                got = {}
            finally:
                self._labeling.discard(key)
            with self._lock:
                spec = self.servers.get(key)
                if spec is None or not got:
                    return
                spec["labels"] = {**(spec.get("labels") or {}), **got}
                self._save()
            if self.on_change:
                self.on_change()

        threading.Thread(target=work, name=f"mcp-label-{key}", daemon=True).start()


def read_only(t, spec: dict | None = None) -> bool:
    """只读：服务器声明了 readOnlyHint，或常用清单里写明这个工具只看不改。都没有的当作会改东西（用之前先问用户）。"""
    if getattr(getattr(t, "annotations", None), "read_only_hint", False):
        return True
    entry = catalog.find(str((spec or {}).get("catalog") or ""))
    return entry is not None and entry.reads_only(t.name)


def how(spec: dict) -> str:
    """怎么连的，一句话（不带密钥）：网址只给主机名，命令只给程序和包名。"""
    s = config.standard(spec)
    if s.get("url"):
        return f"网址 · {urlsplit(str(s['url'])).hostname or ''}"
    args = [str(a) for a in s.get("args") or [] if not str(a).startswith("-")][:2]
    return "本机命令 · " + " ".join([str(s.get("command") or ""), *args])
