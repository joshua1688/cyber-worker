"""游戏的规则本：每个游戏一份，格式都一样，记忆窗口「学会的本事」里那个游戏表格最上面的「规则」一组。

一条规则 = 一行，五种样子（不认具体游戏）：
  text     一句话（怎么赢、大小顺序……）
  choices  一排能开能关的选项（能出的牌型、能用的道具……）：value = [{name, on, by}]
  number   一个数（顺子几张起、几个连成一线……），unit 是后面的字
  switch   一个开关，on_text / off_text 是开 / 关时那句话
  keys     一排按键（移动键、重来键）
每条（choices 是每个选项）记着是谁定的：user（你改的）> seen（玩的时候游戏真实反应）> model（游戏模块 / 模型写的）。
低的改不动高的：你改过的，程序和模型再怎么说都不动。
"""

from __future__ import annotations

import datetime
import threading
from typing import Any

from cyber_worker.engine.ports.memory import RecordStore

TYPES = ("text", "choices", "number", "switch", "keys")
RANK = {"model": 0, "seen": 1, "user": 2}
TEXT_MAX = 200
NUMBER_MAX = 99


def rule(key: str, label: str, kind: str, value: Any, **extra: Any) -> dict:
    """写一条规则（给游戏模块用）。choices 的 value 可以直接给 {名字: 开没开}。"""
    if kind not in TYPES:
        raise ValueError(f"不认识的规则样子：{kind}")
    if kind == "choices" and isinstance(value, dict):
        value = [{"name": n, "on": bool(on)} for n, on in value.items()]
    return {"key": key, "label": label, "type": kind, "value": value, **extra}


def value_of(entries: list[dict], key: str, default: Any = None) -> Any:
    """一条规则现在的值；choices 给 {名字: 开没开}。"""
    e = next((x for x in entries if x.get("key") == key), None)
    if e is None:
        return default
    if e["type"] == "choices":
        return {o["name"]: bool(o.get("on")) for o in e["value"]}
    return e["value"]


def clean(kind: str, value: Any) -> Any:
    """你填的值按样子检查一遍；不对就 ValueError（大白话）。"""
    if kind == "text":
        text = str(value or "").strip()
        if not text:
            raise ValueError("写点什么再保存")
        return text[:TEXT_MAX]
    if kind == "number":
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise ValueError("这里要填一个数") from None
        if not 1 <= n <= NUMBER_MAX:
            raise ValueError(f"填 1 到 {NUMBER_MAX} 之间的数")
        return n
    if kind == "switch":
        return bool(value)
    if kind == "keys":
        keys = value.split() if isinstance(value, str) else list(value or ())
        keys = [str(k).strip() for k in keys if str(k).strip()]
        if not keys:
            raise ValueError("至少写一个键")
        return keys
    raise ValueError("这一条要一个一个选项开关")


def _today() -> str:
    return datetime.date.today().isoformat()


class RuleBook:
    """一个程序一份。线程安全：打牌的后台活在写，记忆窗口同时在改。"""

    def __init__(self, store: RecordStore) -> None:
        self.store = store
        self._lock = threading.Lock()

    def entries(self, program: str) -> list[dict]:
        return self.store.load(program)

    def programs(self) -> list[str]:
        return [p for p in self.store.names() if self.store.load(p)]

    def offer(self, program: str, proposed: list[dict], by: str = "model") -> list[dict]:
        """游戏模块 / 模型给一份规则：没有的加上，有的按谁定的决定改不改。返回合起来以后的整份。"""
        rank = RANK[by]
        with self._lock:
            old = {e["key"]: e for e in self.entries(program)}
            out = []
            for p in proposed:
                e = old.pop(p["key"], None)
                if e is None or e.get("type") != p["type"]:
                    out.append(_stamped(p, by))
                    continue
                e = {**e, "label": p["label"], **{k: v for k, v in p.items() if k not in ("value", "by", "at")}}
                if p["type"] == "choices":
                    e["value"] = _merge_options(e["value"], p["value"], by)
                elif RANK.get(e.get("by", "model"), 0) <= rank and e["value"] != p["value"]:
                    e.update(value=p["value"], by=by, at=_today())
                out.append(e)
            out += old.values()  # 你手加的、这次没提到的：留着
            self.store.save(out, program)
            return out

    def set_value(self, program: str, key: str, value: Any, by: str = "user") -> dict:
        with self._lock:
            items = self.entries(program)
            e = _find(items, key)
            if RANK.get(e.get("by", "model"), 0) > RANK[by]:
                return e
            e.update(value=clean(e["type"], value), by=by, at=_today())
            self.store.save(items, program)
            return e

    def set_option(self, program: str, key: str, name: str, on: bool, by: str = "user") -> dict:
        with self._lock:
            items = self.entries(program)
            e = _find(items, key)
            if e["type"] != "choices":
                raise ValueError("这一条不是一排选项")
            o = next((o for o in e["value"] if o["name"] == name), None)
            if o is None:
                raise KeyError(name)
            if not on and name in e.get("fixed", ()):
                raise ValueError(f"「{name}」关不掉，关了就没法玩了")
            if RANK.get(o.get("by", "model"), 0) > RANK[by]:
                return e
            o.update(on=bool(on), by=by)
            e["at"] = _today()
            self.store.save(items, program)
            return e

    def forget(self, program: str) -> None:
        with self._lock:
            self.store.delete(program)


def _find(items: list[dict], key: str) -> dict:
    e = next((x for x in items if x.get("key") == key), None)
    if e is None:
        raise KeyError(key)
    return e


def _stamped(p: dict, by: str) -> dict:
    e = {**p, "by": by, "at": _today()}
    if p["type"] == "choices":
        e["value"] = [{**o, "by": by} for o in p["value"]]
    return e


def _merge_options(old: list[dict], new: list[dict], by: str) -> list[dict]:
    """选项一个一个合：游戏模块给的顺序为准；谁定的高谁说了算。"""
    rank = RANK[by]
    have = {o["name"]: o for o in old}
    out = []
    for o in new:
        h = have.pop(o["name"], None)
        if h is None or RANK.get(h.get("by", "model"), 0) <= rank:
            out.append({**o, "by": by if h is None or h["on"] != o["on"] else h.get("by", by)})
        else:
            out.append(h)
    return out + list(have.values())
