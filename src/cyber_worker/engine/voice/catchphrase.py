"""口头禅和笑声用得有分寸（phatic expression control）：回答写好以后由程序收拾，不多问模型。

历史里带着自己前几次的回答，模型会照着抄开头，一段时间后每句都用同一个词打头、结尾还来一遍。
- 正经事（难过、出事）：笑声和口头禅一处不留
- 这次没轮到用口头禅：从历史里抄来的去掉
- 同一个打头的词最近几次刚用过：这次去掉；一次回答里同一个口头禅只留第一处
只去掉自成一小句的（前后是标点、空格、换行）；夹在句子里的是正文，不动。去掉以后没话了就照原样。
"""
from __future__ import annotations

import re
from collections.abc import Sequence

BACK = 3  # 打头的词和最近几次比
_LAUGH = r"[哈嘿嘻呵]{2,}|hh+|2333+"
_EDGE = r"[\s，,。.！!？?～~…、]"


def _alone(words: Sequence[str]) -> re.Pattern[str]:
    """自成一小句的笑声和这些口头禅，连同后面的标点。"""
    names = [_LAUGH, *(re.escape(w) for w in sorted(words, key=len, reverse=True))]
    return re.compile(rf"(?:(?<=^)|(?<={_EDGE}))({'|'.join(names)})(?:{_EDGE}+|$)", re.M | re.I)


def _core(word: str) -> str:
    """同一个笑声长短不一样也算同一个。"""
    return "哈" if re.fullmatch(_LAUGH, word, re.I) else word.lower()


def _opening(text: str, found: re.Pattern[str]) -> list[str]:
    """开头连着的那几个笑声、口头禅。"""
    out, at = [], 0
    text = text.lstrip()
    while (m := found.match(text, at)) and m.end() > at:
        out.append(_core(m.group(1)))
        at = m.end()
    return out


def settle(answer: str, before: Sequence[str], quirks: Sequence[str] = (), *, turn: bool = True, serious: bool = False) -> str:
    """quirks：人格里设的口头禅；turn：这次轮到用口头禅；before：最近几次的回答（按先后）。"""
    words = sorted({part for q in quirks for part in (q.strip(), *q.split()) if len(part) > 1})
    found = _alone(words)
    used = {w for text in before[-BACK:] for w in _opening(text, found)}
    opening = len(_opening(answer, found))
    seen: set[str] = set()
    count = 0

    def one(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        word = _core(m.group(1))
        again = word in seen or (count <= opening and word in used)
        seen.add(word)
        if serious or again or (word != "哈" and not turn):
            tail = m.group(0)[len(m.group(1)):]
            return "\n" * min(2, tail.count("\n"))  # 分段照留
        return m.group(0)

    kept = found.sub(one, answer)
    kept = re.sub(r"\n{3,}", "\n\n", re.sub(r"(?m)[ \t]+$", "", kept)).strip()
    return kept if re.search(r"\w", kept) else answer
