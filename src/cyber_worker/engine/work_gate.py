"""一看就要动手的话，不进闲聊那一问（routing cascade）：先用两百来字的短问分一下，说得准的直接去干活。

闲聊那一问带着人设、记忆、规矩，有一万多字，缓存常被干活的长提示挤掉，每次要从头读十来秒；短问不到一秒。
短问只认「明摆着」的：聊天、指着前面说的、拿不准的，照旧走闲聊那一问，由它读懂意思再决定。
"""
from __future__ import annotations

from pathlib import Path

from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message

SECONDS = 6.0
SAID_FROM = 8      # 比这短的多半是打招呼、接话：不多问这一次
SAID_MAX = 1500
YES = "动手"
ASK = Path(__file__).parent / "prompts" / "work_gate.md"


def plainly_work(llm: LLM | None, said: str) -> bool:
    """这句话单看就是要动手；问不到、拿不准都是 False。"""
    said = said.strip()
    if llm is None or len(said) < SAID_FROM:
        return False
    try:
        got = llm.chat([Message("system", ASK.read_text(encoding="utf-8").strip()), Message("user", said[:SAID_MAX])],
                       temperature=0, think=False, max_seconds=SECONDS)
    except (LLMTooLong, LLMUnavailable, LLMError):
        return False
    return got.strip().startswith(YES)
