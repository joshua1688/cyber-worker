"""记住认法（包装器归纳，wrapper induction）：同一个接口认出过的列表在哪、各字段取自哪个键，存下来下次照着认。

接口 = 网站 + 路径（数字、长 id 换成 *，查询参数不算）。每张列表（路径里的下标换成 [*]）记：
- 看到的（seen）：每次通用办法认出一批，各字段取自哪个键各数一次；同一个键占到 SHARE 以上、数到 TRUST 次才算认准。
- 用户定的（user）：某个字段取哪个键（空 = 不要这个字段）。永远压过看到的，看到的不会改它。
下次同一个接口：先按通用办法认，再照记住的补——用户定的字段直接用；认准的只补通用办法没认出的字段；
通用办法漏掉的条（这次列表太短、字段不像）照记住的认回来。网页（HTML、嵌在网页里的数据）不学：只学接口 JSON。"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

from cyber_worker.automation.netcap import records

TRUST = 3          # 同一个键这么多次都这样取才算认准
SHARE = 0.8        # 而且占这个字段所有取法的这么多
LEARN_FROM = 2     # 一张列表至少这么多条才拿来学（一两条认错的不算数）
KEYS_MAX = 3000    # 最多记这么多个接口（太多先丢最久没用的）
SAVE_EVERY = 30.0  # 学到的东西最多攒这么多秒再写盘
_ID_SEG = re.compile(r"^(\d+|[0-9a-f]{8,}|[A-Za-z0-9_-]*\d[A-Za-z0-9_-]{5,})$", re.I)
_PATH = re.compile(r"\.([^.\[]+)|\[(\*|\d+)\]")


def endpoint_key(url: str) -> str:
    """同一个接口的不同请求（不同视频、不同页）得同一个名字：域名 + 路径，像 id 的段换成 *。"""
    u = urllib.parse.urlsplit(url)
    segs = ["*" if _ID_SEG.match(s) else s for s in u.path.split("/") if s]
    return (u.hostname or "") + "/" + "/".join(segs)


def norm_path(path: str) -> str:
    return re.sub(r"\[\d+\]", "[*]", path)


class WrapperBook:
    def __init__(self, file: Path | None = None):
        self.file = file
        self._lock = threading.Lock()
        self._dirty_at = 0.0
        self.data: dict[str, dict] = {}
        if file is not None:
            try:
                self.data = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.data = {}

    # ---------- 学 ----------
    def learn(self, url: str, items: list[dict]) -> None:
        groups: dict[str, list[dict]] = {}
        for item in items:  # 同一条在一份响应里出现两次（一份带作者、一份不带）：两张列表都学
            for it in [item, *({**a, "kind": item.get("kind")} for a in item.get("_also", []))]:
                if str(it.get("path", "")).startswith("$") and not it["path"].startswith(("$page", "$html")) \
                        and it.get("_src"):
                    groups.setdefault(norm_path(it["path"]), []).append(it)
        if not groups:
            return
        key = endpoint_key(url)
        with self._lock:
            ep = self.data.setdefault(key, {"lists": {}})
            ep["used"] = time.time()
            for path, group in groups.items():
                if len(group) < LEARN_FROM and path not in ep["lists"]:
                    continue
                lst = ep["lists"].setdefault(path, {"seen": {}, "user": {}, "kind": ""})
                lst["kind"] = group[0].get("kind") or lst["kind"]
                for it in group:
                    for field, src in it["_src"].items():
                        counts = lst["seen"].setdefault(field, {})
                        counts[src] = counts.get(src, 0) + 1
            self._trim()
            self._dirty_at = self._dirty_at or time.time()
        self._maybe_save()

    def set_field(self, url_or_key: str, path: str, field: str, src: str) -> None:
        """用户定：这张列表的这个字段取 src 这个键（"" = 不要这个字段）。"""
        key = endpoint_key(url_or_key) if "://" in url_or_key else url_or_key
        with self._lock:
            lst = self.data.setdefault(key, {"lists": {}})["lists"].setdefault(
                norm_path(path), {"seen": {}, "user": {}, "kind": ""})
            lst["user"][field] = src.lower()
            self._dirty_at = self._dirty_at or time.time()
        self.save()

    def plan(self, url: str) -> dict[str, dict]:
        """这个接口记住的认法：{列表路径: {"fields": {字段: 键}, "user": {字段, …}, "kind": …}}。"""
        with self._lock:
            ep = self.data.get(endpoint_key(url))
            if not ep:
                return {}
            out = {}
            for path, lst in ep["lists"].items():
                fields = {}
                for field, counts in lst["seen"].items():
                    best, n = max(counts.items(), key=lambda kv: kv[1])
                    if n >= TRUST and n >= SHARE * sum(counts.values()):
                        fields[field] = best
                fields.update(lst["user"])
                out[path] = {"fields": fields, "user": set(lst["user"]), "kind": lst.get("kind", "")}
            return out

    # ---------- 照着认 ----------
    def refine(self, url: str, body: bytes, items: list[dict], now: datetime | None = None) -> list[dict]:
        plan = self.plan(url)
        if not plan:
            return items
        data = records.parse_json(body)
        if data is None:
            return items
        now = now or datetime.now()
        out = list(items)
        by_place = {(it.get("path"), it.get("id")): it for it in out}
        by_id = {it["id"]: it for it in out if it.get("id") and not str(it["id"]).startswith("$")}
        for path, p in plan.items():
            for where, objs in _lists(data, path):
                for i, o in enumerate(objs):
                    if not isinstance(o, dict):
                        continue
                    got = {f: v for f, src in p["fields"].items() if src and (v := records.value_of(
                        f, _get(o, src), now)) is not None}
                    own = str(got.get("id") or f"{where}[{i}]")
                    it = by_id.get(own) or by_place.get((where, own)) or by_place.get((where, f"{where}[{i}]"))
                    if it is None:
                        if not (got.get("text") or got.get("title")):
                            continue  # 没有字的不算一条（和通用办法一个标准）
                        it = {"kind": p["kind"] or "post", "path": where, "id": own}
                        if (up := _enclosing(where, plan, data, now)) is not None:
                            it["parent"] = up
                        out.append(it)
                        by_place[(where, own)] = it
                        if got.get("id"):
                            by_id[own] = it
                    for f, v in got.items():
                        if f in p["user"] or f not in it:
                            it[f] = v
                    for f in p["user"]:
                        if not p["fields"].get(f):
                            it.pop(f, None)  # 用户说不要这个字段
        return out

    # ---------- 存 ----------
    def _trim(self) -> None:
        if len(self.data) > KEYS_MAX:
            for k, _ in sorted(self.data.items(), key=lambda kv: kv[1].get("used", 0))[:len(self.data) - KEYS_MAX]:
                del self.data[k]

    def _maybe_save(self) -> None:
        if self._dirty_at and time.time() - self._dirty_at >= SAVE_EVERY:
            self.save()

    def save(self) -> None:
        if self.file is None:
            return
        with self._lock:
            if not self._dirty_at:
                return
            text = json.dumps(self.data, ensure_ascii=False, default=list)
            self._dirty_at = 0.0
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.file)


def _tokens(path: str) -> list[str]:
    return [m.group(1) if m.group(1) is not None else "[*]" for m in _PATH.finditer(path.removeprefix("$"))]


def _lists(data: object, path: str) -> list[tuple[str, list]]:
    """路径（下标是 [*]）在这份数据里对上的每张列表：(具体路径, 列表)。"""
    found: list[tuple[str, list]] = []

    def walk(node: object, toks: list[str], here: str) -> None:
        if not toks:
            if isinstance(node, list):
                found.append((here, node))
            return
        t, rest = toks[0], toks[1:]
        if t == "[*]":
            if isinstance(node, list):
                for i, x in enumerate(node[:500]):
                    walk(x, rest, f"{here}[{i}]")
        elif isinstance(node, dict):
            k = next((k for k in node if str(k).lower() == t.lower()), None)
            if k is not None:
                walk(node[k], rest, f"{here}.{k}")

    walk(data, _tokens(path), "$")
    return found


def _get(o: dict, src: str) -> object:
    """按小写的相对路径（user_info.nickname）取值；路径上的列表取第一个（和 records._flat 一样）。"""
    node: object = o
    for part in src.split("."):
        if isinstance(node, list):
            node = node[0] if node else None
        if not isinstance(node, dict):
            return None
        k = next((k for k in node if str(k).lower() == part), None)
        if k is None:
            return None
        node = node[k]
    if isinstance(node, list) and node and not isinstance(node[0], (dict, list)):
        return node[0]
    return node


def _enclosing(where: str, plan: dict, data: object, now: datetime) -> str | None:
    """套在别的列表的一条里面的列表（楼中楼）：上级 = 外面那一条的 id。"""
    m = re.match(r"^(.*)\[(\d+)\]\.[^.\[]+$", where)
    if not m:
        return None
    outer, i = m.group(1), int(m.group(2))
    p = plan.get(norm_path(outer))
    if p is None or not p["fields"].get("id"):
        return None
    for w, objs in _lists(data, norm_path(outer)):
        if w == outer and i < len(objs) and isinstance(objs[i], dict):
            v = records.value_of("id", _get(objs[i], p["fields"]["id"]), now)
            return str(v) if v is not None else None
    return None
