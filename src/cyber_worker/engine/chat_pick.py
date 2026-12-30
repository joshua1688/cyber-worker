"""导出聊天截图时挑哪些：用户一句话说要留什么、不要什么，模型照意思挑；真分不清就给几种理解让用户选。

一条记录是一组：你说的一块、助手答的一块（part）。模型照组的编号挑，要只留半边就在编号后面写「问」「答」；编号由程序核对。
"""
from __future__ import annotations

import datetime
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.planner.prompt import as_data
from cyber_worker.engine.ports.llm import LLM, Message

PROMPT = Path(__file__).parent / "prompts" / "chat_pick.md"
HEAD, TAIL = 110, 50   # 一块最多给模型看开头、结尾多少字
OPTIONS_MAX = 4
TITLE_MAX = 24
SECONDS = 40.0
YOU, IT = "you", "it"
_RANGE = re.compile(r"^\s*(\d+)\s*(?:[-–~至到]\s*(\d+))?\s*([问答]?)\s*$")
_SIDES = {"问": (YOU,), "答": (IT,), "": (YOU, IT)}


@dataclass(frozen=True)
class Part:
    key: str          # 记录的编号:you / it
    when: float
    text: str

    @property
    def entry(self) -> str:
        return self.key.rsplit(":", 1)[0]

    @property
    def mine(self) -> bool:
        return self.key.endswith(f":{YOU}")


@dataclass(frozen=True)
class Pick:
    keep: tuple[str, ...] = ()
    question: str = ""  # 分不清、没找到时问用户的一句
    options: tuple[tuple[str, tuple[str, ...]], ...] = field(default=())  # （哪种理解, 挑出来的）
    earlier: bool = False  # 说的在更早的记录里


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= HEAD + TAIL else f"{text[:HEAD]}…{text[-TAIL:]}"


def groups(parts: list[Part]) -> list[list[Part]]:
    """同一条记录的两块放一组，按先后。"""
    out: dict[str, list[Part]] = {}
    for p in parts:
        out.setdefault(p.entry, []).append(p)
    return list(out.values())


def keys_of(raw: object, rows: list[list[Part]]) -> tuple[str, ...]:
    """["3-5", "8答"] → 块的编号，按先后不重复；读不懂的、超出范围的不要。"""
    want: set[str] = set()
    for one in raw if isinstance(raw, list) else [raw]:
        for piece in re.split(r"[,，、\s]+(?=\d)", str(one)):
            if m := _RANGE.match(piece):
                a, b = int(m[1]), int(m[2] or m[1])
                for row in rows[max(1, min(a, b)) - 1:max(a, b)]:
                    want |= {p.key for p in row if p.key.endswith(tuple(f":{s}" for s in _SIDES[m[3]]))}
    return tuple(p.key for row in rows for p in row if p.key in want)


def names_of(keys: Iterable[str], rows: list[list[Part]]) -> str:
    """块的编号 → 模型认的写法：3、4、8答。"""
    on, out = set(keys), []
    for n, row in enumerate(rows, 1):
        got = [p for p in row if p.key in on]
        if got:
            out.append(str(n) if len(got) == len(row) else f"{n}{'问' if got[0].mine else '答'}")
    return "、".join(out)


def pick(llm: LLM, want: str, parts: list[Part], chosen: Iterable[str] = (), more: bool = False,
         now: datetime.datetime | None = None) -> Pick | None:
    """want：用户说的那句；chosen：上一张截图里有的（接着改时在它上面加减）；more：还有更早的记录没给。
    模型没答好是 None（连不上照常抛）。"""
    now = now or datetime.datetime.now()
    rows, lines = groups(parts), []
    for n, row in enumerate(rows, 1):
        lines.append(f"【{n}】{datetime.datetime.fromtimestamp(row[0].when):%m-%d %H:%M}")
        lines += [f"{'用户' if p.mine else '助手'}：{_clip(p.text)}" for p in row]
    ask = [f"聊天记录：\n{as_data(chr(10).join(lines))}",
           "再往前还有更早的记录，这里没给。" if more else "这就是全部记录。",
           f"上一张截图里有：{names_of(chosen, rows) or '没截过'}",
           f"现在：{now:%Y-%m-%d} 星期{'一二三四五六日'[now.weekday()]} {now:%H:%M}", f"用户说：{want}"]
    raw = ask_json(llm, [Message("system", PROMPT.read_text(encoding="utf-8").strip()), Message("user", "\n\n".join(ask))],
                   temperature=0, think=False, max_seconds=SECONDS, tell_errors=True)
    return read(raw, rows, more) if isinstance(raw, dict) else None


def read(raw: dict, rows: list[list[Part]], more: bool) -> Pick:
    """核对模型回的：编号要在范围里，只剩一种理解的选项不算分不清。"""
    got = Pick(keep=keys_of(raw.get("keep"), rows), earlier=more and raw.get("earlier") is True)
    question = " ".join(str(raw.get("question") or "").split())
    options: list[tuple[str, tuple[str, ...]]] = []
    listed = raw.get("options")
    for one in listed if isinstance(listed, list) else []:
        title = " ".join(str(one.get("title") or "").split())[:TITLE_MAX] if isinstance(one, dict) else ""
        if title and (kept := keys_of(one.get("keep"), rows)) and kept not in [k for _, k in options]:
            options.append((title, kept))
    if question and (len(options) > 1 or not got.keep):
        return replace(got, keep=(), question=question, options=tuple(options[:OPTIONS_MAX]))
    return got if got.keep or not options else replace(got, keep=options[0][1])


def search(llm: LLM, want: str, load: Callable[[int], tuple[list[Part], bool]], sizes: Iterable[int],
           chosen: Iterable[str] = ()) -> Pick | None:
    """先看最近的一批；说的在更早的里，就多拿一些再看。load(多少条) → （这些, 还有没有更早的）。"""
    got = None
    chosen = tuple(chosen)
    for size in sizes:
        parts, more = load(size)
        got = pick(llm, want, parts, chosen, more)
        if got is None or not got.earlier or not more:
            break
    return got
