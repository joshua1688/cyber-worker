"""在聊天记录里找引用的原话：看气泡里说过的字和结果卡片上的字（不看步骤），比的时候不管排版记号、标点和空白。"""

from __future__ import annotations

import re
from collections.abc import Iterator

from cyber_worker.engine.quote_chain import without_quote

_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_CARDS = ("show", "moments")  # 页面上能引用的结果卡片
_LOOSE = 0.2  # 引卡片时最多有多少字对不上（「找到的片段」「3 处」、时间这些是页面自己写的）
_SPOKEN = ("text", "hunch", "note", "result", "error")  # 一件事里直接画成气泡的


def normalize(text: str) -> str:
    """只留字和数字。页面把「用户」显示成「你」，这里也一样。"""
    plain = _LINK.sub(r"\1", text).replace("用户", "你")
    return "".join(c for c in plain if c.isalnum()).casefold()


def spoken(entry: dict) -> list[str]:
    """这条记录里说过的每一句。"""
    run = entry.get("run") or {}
    said = [entry.get("you"), entry.get("text"), *(run.get(k) for k in _SPOKEN)]
    for t in run.get("talk") or []:
        said += [t.get("q"), t.get("shown") or t.get("you")]
    return [without_quote(s) for s in said if isinstance(s, str) and s]


def says(entry: dict, wanted: str) -> bool:
    """wanted：normalize 过的。"""
    return any(wanted in normalize(s) for s in spoken(entry)) or any(
        _on_card(card, wanted) for card in (entry.get("run") or {}).get("cards") or [] if card.get("kind") in _CARDS)


def _strings(x: object) -> Iterator[str]:
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)


def _on_card(card: dict, wanted: str) -> bool:
    """引的是卡片上的字：一条由好几段拼成，先后跟存的不一定一样，所以一段段对，绝大多数对得上就是它。"""
    parts = sorted({t for s in _strings(card) if len(t := normalize(s)) > 1}, key=len, reverse=True)
    if any(wanted in t for t in parts):
        return True
    rest = wanted
    for t in parts:
        rest = rest.replace(t, " ")
    # 引得太长截断了、只选了几个字：头尾剩半段，在某一段里就算对上
    lost = sum(len(r) for r in rest.split() if not r.isdigit() and not any(r in t for t in parts))
    return rest != wanted and lost <= len(wanted) * _LOOSE
