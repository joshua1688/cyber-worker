"""记忆：只记用户亲口说的、以后还用得上的事（engine/prompts/memory_extract.md）。存在本机，下次任务带上。"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

PROMPT = Path(__file__).parent / "prompts" / "memory_extract.md"
MAX_ITEMS = 200
SHOWN = 30  # 每次任务最多带几条
KINDS = {"fact", "preference", "procedure"}
_SECRET = re.compile(r"密码|验证码|卡号|身份证|password|\d{6,}", re.I)


class MemoryBook:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def items(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return data if isinstance(data, list) else []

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
                if kind == "add" and op.get("kind") in KINDS:
                    items.append({"kind": op["kind"], "content": content[:200], "quote": quote})
                    changed += 1
                elif kind == "update" and index is not None and before[index] in items:
                    items[items.index(before[index])] = {**before[index], "content": content[:200], "quote": quote}
                    changed += 1
            if changed:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(items[-MAX_ITEMS:], ensure_ascii=False, indent=1), encoding="utf-8")
        return changed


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
