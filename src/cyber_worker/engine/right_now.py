"""刚烫到、钱刚转错这类等不了的事：查资料要几十秒，先用一句话说现在就该做的那一步。"""
from __future__ import annotations

import re
from pathlib import Path

from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message
from cyber_worker.engine.quote_marks import unquoted

SECONDS = 6.0
LONGEST = 60  # 比这长就不是一步了，不用
WAITS = "不急"
_MARKS = re.compile(r"[\s\W_]+")
ASK = Path(__file__).parent / "prompts" / "right_now.md"


def first_step(llm: LLM, said: str) -> str:
    """现在就该做的那一步；不急、问不到、答得不像样都是空的。"""
    try:
        got = llm.chat([Message("system", ASK.read_text(encoding="utf-8").strip()), Message("user", said.strip())],
                       temperature=0, think=False, max_seconds=SECONDS)
    except (LLMTooLong, LLMUnavailable, LLMError):
        return ""
    step = unquoted(got, " \n")
    bare = _MARKS.sub("", step)
    if not bare or WAITS in step or "\n" in step or len(step) > LONGEST or bare in _MARKS.sub("", said):  # 照抄问题的不算
        return ""
    return step
