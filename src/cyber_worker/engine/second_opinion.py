"""换个思路（second opinion）：一件事连着卡住、快要去问用户之前，开一个全新的对话（不带原来的对话历史），
把要做的事、试过什么、现在画面上有什么交给模型，问一次「换你会怎么做」。回答交回原来的对话照着试一次。

只问一次、不带历史：原来的对话里它会沿着自己的思路打转，新对话看材料时没有这个包袱。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMCancelled, LLMError, LLMTooLong, LLMUnavailable, Message

PROMPT = Path(__file__).parent / "prompts" / "second_opinion.md"
TRIED_KEPT = 30      # 交出去的最近几条经过
LINE_MAX = 300       # 每条最多多少字
SCREEN_MAX = 3000    # 画面上的字最多多少
IDEA_MAX = 200
MAX_SECONDS = 90     # 想太久就算了，照原来的提醒去问用户


@dataclass(frozen=True)
class Opinion:
    why: str
    idea: str
    ask_user: bool


def rethink(llm: LLM, goal: str, tried: list[str], screen: str) -> Opinion | None:
    """问一次；问不到、读不懂、没给出做法回 None（调用方照原来的提醒走）。叫停照常抛出。"""
    lines = [x.strip()[:LINE_MAX] for x in tried if x.strip()][-TRIED_KEPT:]
    material = (f"<goal>\n{goal.strip()}\n</goal>\n\n<tried>\n" + "\n".join(lines)
                + f"\n</tried>\n\n<screen>\n{screen.strip()[:SCREEN_MAX] or '（没有读到画面上的字）'}\n</screen>")
    try:
        raw = ask_json(llm, [Message("system", PROMPT.read_text(encoding="utf-8")), Message("user", material)],
                       temperature=0.3, think=True, max_seconds=MAX_SECONDS)
    except LLMCancelled:
        raise
    except (LLMUnavailable, LLMError, LLMTooLong):
        return None
    idea = str((raw or {}).get("idea") or "").strip()[:IDEA_MAX]
    if not idea:
        return None
    return Opinion(str((raw or {}).get("why") or "").strip()[:IDEA_MAX], idea, bool((raw or {}).get("ask_user")))
