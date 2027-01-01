"""贴几句自己说过的话就填好人格：模型读懂整段话，在人格测试的现有选项里挑看得出来的。

每一项都要带原话，程序核对：原话里没有的、不在选项里的不算。看不出来的留给页面填默认。
"""
from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.planner.prompt import as_data
from cyber_worker.engine.ports.llm import LLM, Message, cancel_on

PROMPT = Path(__file__).parent / "prompts" / "own_words.md"
SECONDS = 10.0  # 最多等这么久（排队也算在里面），再慢就用页面上的简单办法
TEXT_MAX = 3000
QUOTE_MIN = 2  # 依据至少要这么多个字
QUOTE_USES = 2  # 一句话最多当几道题的依据：拿同一句答遍所有题是在硬凑，全不算


@dataclass(frozen=True)
class Question:
    id: str
    q: str
    options: tuple[str, ...]  # 「名字：说明」，模型回的是名字（号码会数错一位）


@dataclass(frozen=True)
class Seen:
    answers: dict[str, int] = field(default_factory=dict)  # 题的编号 → 第几个选项（从 0 起）
    likes: tuple[str, ...] = ()
    child: bool = False


def _flat(text: object) -> str:
    return "".join(c for c in str(text) if c.isalnum()).casefold()


def _rows(raw: object) -> Iterable[dict]:
    return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


def check(raw: dict, text: str, questions: list[Question], likes: list[str]) -> Seen:
    said = _flat(text)

    def backed(quote: object) -> bool:
        q = _flat(quote or "")
        return len(q) >= QUOTE_MIN and q in said

    names = {q.id: [_flat(o.split("：")[0]) for o in q.options] for q in questions}
    answers: dict[str, int] = {}
    uses = Counter(_flat(x.get("from")) for x in _rows(raw.get("picks")))
    for x in _rows(raw.get("picks")):
        qid, pick = str(x.get("id")), _flat(str(x.get("pick") or "").split("：")[0])
        if pick in names.get(qid, []) and backed(x.get("from")) and uses[_flat(x["from"])] <= QUOTE_USES:
            answers[qid] = names[qid].index(pick)
    liked = {str(x.get("name")) for x in _rows(raw.get("likes")) if backed(x.get("from"))}
    return Seen(answers, tuple(t for t in likes if t in liked), backed(raw.get("child")))


def read(llm: LLM, text: str, questions: list[Question], likes: list[str], seconds: float = SECONDS) -> Seen | None:
    """看出来的；模型太慢、没答好是 None（连不上照常抛）。"""
    text = text[:TEXT_MAX]
    asked = "\n\n".join(f"【{q.id}】{q.q}\n" + "\n".join(f"- {o}" for o in q.options) for q in questions)
    messages = [Message("system", PROMPT.read_text(encoding="utf-8").strip()),
                Message("user", f"题：\n{asked}\n\n爱好名单：{'、'.join(likes)}\n\n他说过的话：\n{as_data(text)}")]
    late = threading.Event()
    timer = threading.Timer(seconds, late.set)
    timer.daemon = True
    timer.start()
    try:
        with cancel_on(late):
            raw = ask_json(llm, messages, temperature=0, think=False, max_seconds=seconds)
    finally:
        timer.cancel()
    return check(raw, text, questions, likes) if raw and not late.is_set() else None
