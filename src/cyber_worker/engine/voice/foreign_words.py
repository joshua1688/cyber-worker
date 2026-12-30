"""中文回答里冒出来的外文词（code-switching）：夹在汉字中间的单个小写外文词，不是用户说过的、也不是读到的内容里有的。

只问模型这一个词该怎么说，由程序原位换掉，不重写整段；模型说是专名、行话就照原样。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from cyber_worker.engine.links import find_links
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMUnavailable, Message

_HAN = r"[\u4e00-\u9fff]"
_WORD = re.compile(rf"(?:(?<={_HAN})|(?<={_HAN}\s))([a-z]{{3,}})(?=\s?(?:{_HAN}|[，。！？、；：,!?]|$))", re.M)
_KEPT = re.compile(r"```.*?```|`[^`]*`|「[^」]*」|“[^”]*”|\"[^\"]*\"|《[^》]*》|（[^）]*）|\([^)]*\)",
                   re.S)  # 引的原话、代码、注的原文
MOST = 5  # 一份回答里这么多个以上：多半本来就在讲外文内容，不动

PROMPT = """下面几句中文里夹了外文词。逐个判断：
- 日常意思、有顺口的中文说法的：给出放进原句正好通顺的中文词，只给替换的词本身。
- 名字（人、产品、网站、命令、型号）或者大家平时就直接这么说的：原样写回这个词。
只回 JSON：{"words": {"外文词": "换成什么"}}"""


def strays(answer: str, known: Iterable[str]) -> list[tuple[str, str]]:
    """（外文词, 它在的那一行）。known：用户说过的、这次读到的内容，里面有的词不算。"""
    seen = " ".join(known).lower()
    skip = [m.span() for m in _KEPT.finditer(answer)]
    links = [(a, b) for a, b, _ in find_links(answer)]
    out: dict[str, str] = {}
    for m in _WORD.finditer(answer):
        word = m[1]
        if (word in out or any(a <= m.start() < b for a, b in (*skip, *links))
                or re.search(rf"(?<![a-z]){word}(?![a-z])", seen)):
            continue
        out[word] = answer[answer.rfind("\n", 0, m.start()) + 1:].split("\n", 1)[0].strip()
    return list(out.items()) if len(out) <= MOST else []


def put_right(llm: LLM, answer: str, known: Iterable[str]) -> str:
    """把冒出来的外文词换成中文；没有、答不上来就照原样。"""
    found = strays(answer, known)
    if not found:
        return answer
    try:
        raw = ask_json(llm, [Message("system", PROMPT), Message("user", "\n".join(f"{w}：{line}" for w, line in found))],
                       temperature=0, retries=0)
    except LLMUnavailable:  # 换词是顺带的：连不上也不能耽误交差
        return answer
    words = raw.get("words") if isinstance(raw, dict) else None
    if not isinstance(words, dict):
        return answer
    for word, _ in found:
        new = str(words.get(word) or "").strip()
        if new and len(new) <= 8 and re.fullmatch(rf"{_HAN}+", new):  # 只收纯中文的短词
            answer = re.sub(rf"(?<={_HAN})\s?{word}(?![A-Za-z])(?:\s(?={_HAN}))?", new, answer)
    return answer
