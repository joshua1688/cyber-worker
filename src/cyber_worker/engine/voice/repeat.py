"""不反复说同一句（n-gram 重复的句子级版本）：提示里带着最近几轮对话，模型爱把自己上次的俏皮话、感叹原样搬过来，
搬一次以后每一轮的对话里又都有它，就越抄越多。

回答按小句比：最近几次说过的（一字不差或只差一两个字）找出来，请模型就着眼前的内容重写；改坏了就把那一小句去掉。
带数字、书名、引号、链接的小句是事实，重复也正常，不算；改一版通知、清单时照旧的那几行也不算。
"""

from __future__ import annotations

import difflib
import re

from cyber_worker.engine.links import find_links
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.voice.humanize import STICKER_MARK
from cyber_worker.engine.voice.rewrite import LONG, keeps_facts, layout

BACK = 8        # 和最近几次回答比
MIN_CHARS = 7   # 「好的」「已经发了」这种短的重复正常
MANY = 3        # 重复的比这多、又占到 MOST 以上：是同样的内容又要了一遍，不是口头禅
MOST = 0.25
DRAFT_ROWS = 4  # 至少这么多行对得上才说得上是改稿
SAME = 0.8      # 像到这个程度算同一句
_CLAUSE = re.compile(r"[^，。！？!?；;…~\n]+")
_WORDS = re.compile(r"[\W_]+")
_FACT = re.compile(r"\d|《|「|“|`")
_PIECE = re.compile(r"([^，。！？!?；;…~\n]*)([，。！？!?；;…~]*)")  # 一小句和它后面的标点
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.、)）])\s*")

PROMPT = """下面是一段要发给用户的话。里面这几小句，你最近已经原样说过了，再说一遍像复读机：
{stale}
把这几小句改掉：就着这次的内容说点不一样的，没什么可说的就直接去掉。不能换个词还是同一个意思、同一个梗。
别的地方一个字不动：事实、数字、名字、引号里的话、链接、分段、表情包的位置（「{mark}」）都照旧。
只回一个 JSON 对象：{{"text": "改好的话"}}"""


def _bare(text: str) -> str:
    return _WORDS.sub("", text).lower()


def _clauses(text: str) -> list[str]:
    return [c.strip() for c in _CLAUSE.findall(text) if len(_bare(c)) >= MIN_CHARS]


def _alike(a: str, b: str) -> bool:
    a, b = _bare(a), _bare(b)
    return bool(a and b) and (a == b or difflib.SequenceMatcher(None, a, b).ratio() >= SAME)


def _revised(answer: str, before: list[str]) -> str:
    """同一份东西的新版里照旧的那几行：一半以上的行都和以前某一次回答对得上，整份是改稿，对得上的都算；
    不到一半的，这一行和它挨着的一行在那次回答里也挨着才算（中间空了行的是另一段）。"""
    rows = answer.split("\n")
    kept: set[int] = set()
    for text in before[-BACK:]:
        old = text.split("\n")
        same = [[j for j, o in enumerate(old) if _alike(row, o)] for row in rows]
        carried = {i for i, js in enumerate(same) if js}
        if len(carried) >= DRAFT_ROWS and len(carried) * 2 > sum(bool(_bare(x)) for x in rows):
            kept |= carried
        for i in range(len(rows) - 1):
            if any(j + 1 in same[i + 1] for j in same[i]):
                kept |= {i, i + 1}
    return "\n".join(rows[i] for i in sorted(kept))


def stale(answer: str, before: list[str], said: str = "") -> list[str]:
    """answer 里最近已经说过的小句。said：用户这次的原话（照着他的话说不算重复）。"""
    old = {_bare(c) for text in before[-BACK:] for c in _clauses(text)}
    asked = _bare(said)
    kept = _clauses(_revised(answer, before))
    out = []
    for c in _clauses(answer):
        words = _bare(c)
        if _FACT.search(c) or find_links(c) or words in asked or c in kept:
            continue
        if any(words == o or difflib.SequenceMatcher(None, words, o).ratio() >= SAME for o in old):
            out.append(c)
    return [] if len(out) > MANY and len(out) >= MOST * len(_clauses(answer)) else out


def _without(text: str, clauses: list[str]) -> str:
    """去掉这几小句，连同它们的标点；去掉的是一句的末尾，前一小句就接过句末的标点。只剩序号、列表记号的行也去掉。"""
    left, lines = list(clauses), []
    for line in text.split("\n"):
        mark = m.group(0) if (m := _BULLET.match(line)) else ""
        kept: list[list[str]] = []
        cut = False
        for words, stop in _PIECE.findall(line[len(mark):]):
            if words.strip() in left:
                left.remove(words.strip())
                cut = True
                if kept and kept[-1][1][-1:] in "，；;" and stop[-1:] not in "，；;":
                    kept[-1][1] = stop
            elif words or stop:
                kept.append([words.lstrip() if not kept else words, stop])
        body = "".join(w + p for w, p in kept)
        if not cut:
            lines.append(line)
        elif body.strip():
            lines.append(mark + body.rstrip("，；; "))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def freshen(llm: LLM | None, answer: str, before: list[str], said: str = "") -> str:
    """最近说过的小句换掉；没有重复（大多数时候）不多问模型。整段都是重复的、又改不好时照原样留着。"""
    if llm is None or len(answer) > LONG:  # 长回答里重复的多是同一件事的正文、提醒，不是俏皮话
        return answer
    old = stale(answer, before, said)
    if not old:
        return answer
    raw = ask_json(llm, [Message("system", PROMPT.format(stale="\n".join(f"- {c}" for c in old), mark=STICKER_MARK)),
                         Message("user", (f"用户说的：{said}\n\n" if said else "") + f"要改的话：\n{answer}")],
                   temperature=0.7, think=False)
    fixed = str((raw or {}).get("text") or "").strip()
    if fixed and keeps_facts(answer, fixed) and layout(fixed) == layout(answer) and not stale(fixed, before, said):
        return fixed
    return _without(answer, old) or answer
