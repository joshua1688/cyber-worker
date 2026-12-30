"""一个页面没看到尽头就下了结论：没看的那部分会不会让结论变（partial view check）。

看菜谱划到了最后一步、三天的天气都看到了，下面只剩推荐和评论，不用退回重看；车次、评论只看了几屏就说最早、最便宜，要退回。
"""
from __future__ import annotations

from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message

SECONDS = 15.0
ANSWER_MAX = 4000
STEPS_MAX = 900
ASK = Path(__file__).parent / "prompts" / "unseen_rest.md"


def matters(llm: LLM | None, request: str, answer: str, steps: str, left: bool = False) -> bool:
    """没看的那部分要不要紧；问不到模型就当要紧。left：没看完的是前面离开了的列表，不是最后停在的页面。"""
    if llm is None:
        return True
    ask = ASK.read_text(encoding="utf-8").format(request=request, answer=answer[:ANSWER_MAX], steps=steps[-STEPS_MAX:])
    try:
        raw = ask_json(llm, [Message("user", ask)], retries=0, temperature=0, think=False, max_seconds=SECONDS)
    except (LLMTooLong, LLMUnavailable, LLMError):
        return True
    if raw and left:  # 离开了的列表只在要从里面比、数时才要紧
        return raw.get("need") == "比" and _open({**raw, "page": "列表"}, steps)
    return not raw or _open(raw, steps)


def _open(raw: dict, steps: str) -> bool:
    """照模型看清的几样算：要从整个列表里比、数的，只有按要比的排过序才算够；别的看要的东西齐没齐。"""
    if raw.get("need") == "比" and raw.get("page") != "详情":
        done = str(raw.get("sorted") or "").strip()
        return len(done) < 2 or done not in steps
    return raw.get("got") is not True
