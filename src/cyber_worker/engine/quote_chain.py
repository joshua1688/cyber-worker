"""引用链（reply chain）：平台只给一层引用，顺着消息账（MessageLog）一层层往上找到源头，
再对上那条消息属于助手的哪件事，写成一段「前情」放在用户的话前面，给助手看。"""
from __future__ import annotations

import re
from collections.abc import Callable

from cyber_worker.engine.ports.notify import Logged, MessageLog

DEPTH = 5          # 最多往上找几层（防绕圈）
LINE_MAX = 120     # 前情里每条最多带多少字
RECALL_MAX = 300   # 那件事的说明最多多少字
QUOTE_HEAD = re.compile(r"^（引用(助手|我自己)?(?:说)?的：「[\s\S]*?」）")  # 引用回复写在话前面的那段
PRELUDE = re.compile(r"^【前情：[^【】]*】")  # 写在话前面的前情（页面上不显示）
WHO = {"bot": "助手说", "user": "我说"}


def without_quote(text: str) -> str:
    """去掉写在话前面的引用和前情，只剩这次说的。"""
    return PRELUDE.sub("", QUOTE_HEAD.sub("", text))


def walk(log: MessageLog | None, bot: str, chat: str, reply_to: str) -> list[Logged]:
    """被引用的那条起往上找：[被引用的, 它引用的, …]，找不到或绕回来就停。"""
    out: list[Logged] = []
    seen: set[str] = set()
    up = reply_to
    while log is not None and up and up not in seen and len(out) < DEPTH:
        seen.add(up)
        item = log.get(bot, chat, up)
        if item is None:
            break
        out.append(item)
        up = item.reply_to
    return out


def _short(text: str, limit: int = LINE_MAX) -> str:
    t = " ".join(str(text).split()).replace("【", "[").replace("】", "]")
    return t[:limit] + "…" if len(t) > limit else t


def prelude(found: list[Logged], platform: tuple[tuple[str, str], ...] = (),
            recall: Callable[[str], str] | None = None) -> str:
    """前情：被引用那条更早的几层（从最早的起）+ 对上的那件事。没什么可补的回空。
    found：消息账里找到的 [被引用的, 它引用的, …]；消息账里断了，用平台自己给的更早几层（platform，从最早的起）。"""
    earlier = [(x.by, x.text) for x in reversed(found[1:])]
    if not earlier and platform:
        earlier = [(by, text) for by, text in platform if text]
    parts = []
    if earlier:
        chain = " → ".join(f"{WHO.get(by, '有人说')}「{_short(text)}」" for by, text in earlier)
        parts.append(f"被引用的那条是在接着这些说的（从最早的起）：{chain}")
    run_id = next((x.run_id for x in found if x.run_id), "")
    about = _short(recall(run_id), RECALL_MAX) if run_id and recall is not None else ""
    if about:
        parts.append(f"那件事：{about}")
    return f"【前情：{'；'.join(parts)}】" if parts else ""
