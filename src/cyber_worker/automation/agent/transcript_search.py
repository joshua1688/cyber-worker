"""在聊天记录里找引用的原话：只看气泡里说过的字（不看步骤、卡片），比的时候不管排版记号、标点和空白。"""

from __future__ import annotations

import re

from cyber_worker.engine.quote_chain import without_quote

_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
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
    return any(wanted in normalize(s) for s in spoken(entry))
