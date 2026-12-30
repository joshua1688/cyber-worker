"""回答拆成几条消息（message bubbles）：助手窗口和聊天软件里的机器人用同一套规则（页面 static/assistant/bubbles.js）。

- 回答里空一行就是下一条；连着的清单条目合成一条（一眼看全，不刷屏）
- 闲聊最多 CHAT_MAX 条，多的并进最后一条；干活的结果不限条数
- 干活的结果写了排版（小标题、单独一行的加粗字、代码块、提示框、表格、两条以上列表）：整段一条
- 表情包占位 STICKER_MARK 单独一条，聊天软件里不发这条
"""
from __future__ import annotations

import re

from cyber_worker.engine.voice.humanize import STICKER_MARK

CHAT_MAX = 7  # 和页面的 BUBBLES 一样（后台按话量最多拆 6 条，再加一条改错字）

_LIST_ITEM = re.compile(r"^\s*(?:\d+[.、．)）]|[-•·*]\s)")
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$")
_BOLD_LINE = re.compile(r"^\*\*([^*\n]{1,30})\*\*\s*[:：]?\s*$")
_LIST = re.compile(r"^\s*(?:(\d+)[.、．)）]|[-*•·])\s+(.*)$")
_FENCE = re.compile(r"^\s*```\s*([\w+-]*)\s*$")
_ALERT = re.compile(r"^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION|说明|提示|小贴士|重要|注意|警告|小心)\]\s*(.*)$", re.I)
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_GAP = re.compile(r"\n\s*\n")


def is_rich(text: str) -> bool:
    """写了排版的回答（和页面 markdown.isRich 一样）：整段一条、照积木画。"""
    lines = str(text or "").split("\n")
    nxt = [*lines[1:], ""]
    if any(_HEADING.match(x) or _BOLD_LINE.match(x) or _FENCE.match(x) or _ALERT.match(x)
           or ("|" in x and _TABLE_SEP.match(n)) for x, n in zip(lines, nxt, strict=True)):
        return True
    return sum(1 for x in lines if _LIST.match(x)) >= 2


PIECE_FROM = 800  # 闲聊里写出来的长文（计划、信）：和干活的结果一样排版（页面 run.js 同一个数）


def split(text: str, task: bool = False) -> list[str]:
    """回答 → 一条一条的消息。task：干活的结果（不限条数，有排版整段一条）；否则是闲聊。"""
    text = str(text or "").strip()
    if not text:
        return []
    task = task or len(text) > PIECE_FROM
    if task and is_rich(text):
        return [text]
    parts: list[str] = []
    for x in (p.strip() for p in _GAP.split(text)):
        if not x:
            continue
        if parts and _LIST_ITEM.match(x) and _LIST_ITEM.match(parts[-1]):
            parts[-1] += "\n" + x
        else:
            parts.append(x)
    most = None if task else CHAT_MAX
    if most is not None and len(parts) > most:
        parts = [*parts[:most - 1], "\n".join(parts[most - 1:])]
    return parts


def for_chat_app(text: str, task: bool = False, sticker: bool = False) -> list[str]:
    """聊天软件里发的几条。sticker：有表情包要发，占位 STICKER_MARK 单独一条留着（发图的位置，
    和页面一样：没写位置就放最后）；没有就去掉占位。"""
    out: list[str] = []
    for p in split(text, task):
        if sticker and STICKER_MARK in p and p != STICKER_MARK:  # 占位和字连在一起：拆开，位置照旧
            head, _, tail = p.partition(STICKER_MARK)
            out += [x for x in (head.strip(), STICKER_MARK, tail.replace(STICKER_MARK, "").strip()) if x]
        elif p == STICKER_MARK:
            out += [p] if sticker else []
        elif p.replace(STICKER_MARK, "").strip():
            out.append(p.replace(STICKER_MARK, "").strip())
    if out.count(STICKER_MARK) > 1:  # 只发一张：留第一个位置
        first = out.index(STICKER_MARK)
        out = out[:first + 1] + [x for x in out[first + 1:] if x != STICKER_MARK]
    if sticker and STICKER_MARK not in out:
        out.append(STICKER_MARK)
    return out


def gap(next_text: str) -> float:
    """两条之间停多久（秒），像在打下一条：一个字补发得快，长的停久一点，最多 0.9 秒（和页面 bubbleGap 一样，去掉随机）。"""
    n = len(re.sub(r"\s", "", next_text))
    return 0.2 if n <= 1 else min(900, 200 + n * 20) / 1000
