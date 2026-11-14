"""记忆：只记用户亲口说的、以后还用得上的事（engine/prompts/memory_extract.md）。存在本机，下次任务带上。"""

from __future__ import annotations

import datetime
import json
import re
import threading
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.ports.memory import RecordStore

PROMPT = Path(__file__).parent / "prompts" / "memory_extract.md"
MAX_ITEMS = 200
SHOWN = 30  # 每次任务最多带几条
KINDS = {"fact", "preference", "procedure"}
_SECRET = re.compile(r"密码|验证码|卡号|身份证|password|\d{6,}", re.I)


class JsonFileStore:
    """存成一个 JSON 文件：测试用，也用来读以前的 memory.json。"""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self, key: str = "") -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return data if isinstance(data, list) else []

    def names(self) -> list[str]:
        return [""]

    def delete(self, key: str = "") -> None:
        self.save([], key)

    def save(self, items: list[dict], key: str = "") -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


class InMemoryStore:
    """不落盘：测试、没接数据库时用。"""

    def __init__(self) -> None:
        self.data: dict[str, list[dict]] = {}

    def load(self, key: str = "") -> list[dict]:
        return list(self.data.get(key, []))

    def save(self, items: list[dict], key: str = "") -> None:
        self.data[key] = list(items)

    def names(self) -> list[str]:
        return sorted(self.data)

    def delete(self, key: str = "") -> None:
        self.data.pop(key, None)


class MemoryBook:
    def __init__(self, store: RecordStore | Path) -> None:
        self.store = JsonFileStore(store) if isinstance(store, Path) else store
        self._lock = threading.Lock()

    def items(self) -> list[dict]:
        return self.store.load()

    def lines(self) -> tuple[str, ...]:
        return tuple(i["content"] for i in self.items()[-SHOWN:])

    def apply(self, ops: list, said: str) -> int:
        """按模型给的改动更新。代码再核一遍：原话得真是用户说的，密码这类一律不记。"""
        changed = 0
        with self._lock:
            items = self.items()
            before = list(items)
            for op in ops if isinstance(ops, list) else []:
                if not isinstance(op, dict):
                    continue
                kind, content, quote = op.get("op"), str(op.get("content", "")).strip(), str(op.get("quote", "")).strip()
                index = _index(op.get("target"), before)
                if kind == "forget" and index is not None and before[index] in items:
                    items.remove(before[index])
                    changed += 1
                    continue
                if not content or not quote or quote not in said or _SECRET.search(content + quote):
                    continue
                if (op.get("kind") if kind == "add" else (before[index] if index is not None else {}).get("kind")) \
                        == "procedure" and not _FROM_NOW.search(quote):
                    continue  # 「以后都这样做」要原话里真有「以后、每次」：这次任务的要求（「这次只用鼠标点」）不当成长期规矩
                if kind == "add" and op.get("kind") in KINDS:
                    items.append({"kind": op["kind"], "content": content[:200], "quote": quote,
                                  "at": datetime.date.today().isoformat()})
                    changed += 1
                elif kind == "update" and index is not None and before[index] in items:
                    items[items.index(before[index])] = {**before[index], "content": content[:200], "quote": quote}
                    changed += 1
            if changed:
                self.store.save(items[-MAX_ITEMS:])
        return changed


_FROM_NOW = re.compile(r"以后|往后|今后|此后|下次|下回|每次|每回|每一次|一直|总是|始终|永远|一律|从现在起|从今天起|从今往后")


def _index(target: object, items: list) -> int | None:
    m = re.fullmatch(r"#(\d+)", str(target or ""))
    if not m:
        return None
    i = int(m.group(1)) - 1
    return i if 0 <= i < len(items) else None


def extract(llm: LLM, book: MemoryBook, said: list[str]) -> int:
    """这次任务用户说的话里有没有以后用得上的。只看用户的话，看不到屏幕。读不懂就不记。"""
    words = "\n".join(f"{i}. {t}" for i, t in enumerate(said, start=1))
    known = "\n".join(f"#{i}. {x['content']}" for i, x in enumerate(book.items(), start=1)) or "（没有）"
    raw = ask_json(llm, [Message("system", PROMPT.read_text(encoding="utf-8")),
                         Message("user", f"已有记忆：\n{known}\n\n用户这次说的话：\n{words}")], temperature=0, think=True)
    return book.apply((raw or {}).get("ops"), "\n".join(said))
