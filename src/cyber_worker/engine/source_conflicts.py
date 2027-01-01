"""查到的资料互相打架时（conflicting evidence）：信错了会出事的，回答照更稳的那种写。
哪里打架由模型找；引的字在不在资料里、在不在回答里由程序核对，对不上的不算。"""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.engine import passages
from cyber_worker.engine.cite import Source, marks
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message
from cyber_worker.engine.ports.web import SearchResult

SECONDS = 25.0
EACH = 700  # 每个来源给模型看多少字
SOURCES = 14
ANSWER_MAX = 6000
SHOWN = 3
QUOTE_MIN = 6
ASK = Path(__file__).parent / "prompts" / "source_conflicts.md"
_AI_PAGE = re.compile(r"/ai[-_]?(?:qa|ask|answers?|chat)(?:/|$)", re.I)


@dataclass(frozen=True)
class Conflict:
    source: Source
    quote: str      # 资料里的那句
    answer: str     # 回答里和它打架的那几个字；没提到是空的


def told(rows: Sequence[Conflict]) -> str:
    """退回时给模型的话。"""
    listed = "；".join(f"[{c.source.n}] 写着「{c.quote}」，" + (f"回答写的是「{c.answer}」" if c.answer else "回答没提")
                      for c in rows)
    return (f"查到的资料里有比回答更严的说法：{listed}。信错了会出事，照更稳的那种写，结论一起改，标上出处；"
            "说法不一就直说，写明先问谁、去哪里确认")


def by_people(results: Iterable[SearchResult]) -> list[SearchResult]:
    """去掉网址上就标明是 AI 问答的页面：不能当依据。"""
    return [r for r in results if not _AI_PAGE.search(urllib.parse.urlparse(r.url).path)]


def _flat(text: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", text)


def _there(quote: str, text: str) -> bool:
    return len(_flat(quote)) >= QUOTE_MIN and _flat(quote) in _flat(text)


def proved(raw: object, sources: Sequence[Source], answer: str) -> list[Conflict]:
    """只留引文对得上的。"""
    listed = raw.get("conflicts") if isinstance(raw, dict) else None
    known, found = {s.n: s for s in sources}, []
    for x in listed if isinstance(listed, list) else []:
        if not isinstance(x, dict) or not isinstance(n := x.get("n"), int) or (s := known.get(n)) is None:
            continue
        quote, ours = " ".join(str(x.get("quote") or "").split()).strip("…. "), str(x.get("answer") or "").strip()
        if not _there(quote, s.text) or _there(quote, answer) or (ours and _flat(ours) not in _flat(answer)):
            continue
        found.append(Conflict(s, quote, ours))
    return found[:SHOWN]


def review(llm: LLM | None, request: str, answer: str, sources: Sequence[Source]) -> list[Conflict]:
    """资料里比回答更严的说法；没有、问不到模型是空的。"""
    usable = [s for s in sources if s.text and not s.gone][:SOURCES]
    if llm is None or not usable:
        return []
    shown = "\n\n".join(f"[{s.n}]{f'（{s.published} 发布）' if s.published else ''} "
                        f"{passages.pick(s.text, f'{request} {answer[:500]}', EACH)[0][:EACH]}" for s in usable)
    ask = ASK.read_text(encoding="utf-8").format(request=request, answer=answer[:ANSWER_MAX], sources=shown)
    try:
        raw = ask_json(llm, [Message("user", ask)], retries=0, temperature=0, think=False, max_seconds=SECONDS)
    except (LLMTooLong, LLMUnavailable, LLMError):
        return []
    return proved(raw, usable, answer)


def warned(row: Conflict, marked: str) -> bool:
    """带编号的回答里已经标着这个来源、又不再是原来那句。"""
    return bool(row.answer) and _flat(row.answer) not in _flat(marked) and row.source.n in marks(marked)


def note(rows: Iterable[Conflict]) -> str:
    """改过还是没提到的要紧提醒：写在回答最后。"""
    listed = "；".join(f"「{c.quote}」（{c.source.site}）" for c in rows)
    return f"注意：查到的资料里也有不一样的说法：{listed}。先按更稳的来，确认过再定。"
