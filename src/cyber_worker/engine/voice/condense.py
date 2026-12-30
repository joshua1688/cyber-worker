"""写长了的稿子压到要求的字数（extractive compression）：模型改写常常越改越长，数字数也数不准。
这里模型只管挑「哪几句删了不影响」，删几句、删到多少字由程序算；留下的句子一个字不改。
"""
from __future__ import annotations

import logging
import re

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMError, Message

log = logging.getLogger(__name__)
SECONDS = 60.0
SENTENCES_MIN = 4  # 头尾两句不删：句子太少没得挑
_SENTENCE = re.compile(r"[^。！？!?…\n]+[。！？!?…]*[”’」』）)]*|\n+")
ASK = ("下面这篇写长了，每句前面有编号。挑出删掉以后不影响意思、前后仍然接得上的句子，最可以删的排最前面，"
       "多挑几句备用（加起来至少 {over} 字）。讲清一件事少不了的、开头和结尾的不挑。"
       "只回 JSON：{{\"drop\": [编号, …]}}")


def size(text: str) -> int:
    """字数：标点算，空白不算。"""
    return len(re.sub(r"\s", "", text))


def condense(llm: LLM, text: str, low: int, high: int) -> str:
    """整句整句地删到 low–high 字；本来就不超、删不到这个范围是原文。"""
    if size(text) <= high:
        return text
    parts = _SENTENCE.findall(text)
    numbered = [i for i, p in enumerate(parts) if p.strip()]
    if len(numbered) < SENTENCES_MIN:
        return text
    listing = "\n".join(f"{n}. {parts[i].strip()}" for n, i in enumerate(numbered, 1))
    try:
        got = ask_json(llm, [Message("system", ASK.format(over=round((size(text) - low) * 1.3))), Message("user", listing)],
                       temperature=0.0, think=False, max_seconds=SECONDS)
    except LLMError as e:
        log.warning("压字数没问成：%s", e)
        return text
    picks = (got or {}).get("drop")
    left = size(text)
    for n in picks if isinstance(picks, list) else ():
        if left <= high:
            break
        if not isinstance(n, int) or not 1 < n < len(numbered):  # 头尾两句不动
            continue
        i = numbered[n - 1]
        if left - size(parts[i]) >= low:
            left -= size(parts[i])
            parts[i] = ""
    if left > high:
        return text
    return re.sub(r"\n{3,}", "\n\n", "".join(parts)).strip()
