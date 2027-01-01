"""替用户写给别人的话里，不能有他没说过的事：发出去对方会当真（「我订好位了」）。写完用一个短问挑出来改掉。"""
from __future__ import annotations

import re

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMError, LLMTooLong, LLMUnavailable, Message
from cyber_worker.engine.voice.deliverable import blank

CHECK_MAX = 400   # 比这长的是文章、材料，另有规矩
SHRINK = 0.2      # 改完只剩这么点的：多半改坏了，留原来的
SECONDS = 8.0
_MARKS = re.compile(r"[\W_]+")
ASK = ("用户让助手替他写一段发给别人的话。对照用户的原话，看这段话里有没有替他编的具体事："
       "已经做了什么安排、几点、哪天、在哪里、什么理由、他的处境、以后要怎样，他一个字没提，对方看了会当真。"
       "客气话、称呼、请求、感受、把他的意思换个说法，都不算编。\n"
       '只回 JSON：{"made_up": ["编的那几处，照抄"], "text": "去掉或换掉编的之后的整段，别的一字不动"}。'
       "没有编的，made_up 给空的，text 给空字符串。")


def _pairs(text: str) -> set[str]:
    text = _MARKS.sub("", text)
    return {text[i:i + 2] for i in range(len(text) - 1)}


def honest(llm: LLM, text: str, draft: str) -> str:
    """去掉替用户编的事；问不到、改坏了就还是原来那份。"""
    if not draft or len(draft) > CHECK_MAX:
        return draft
    try:
        got = ask_json(llm, [Message("system", ASK), Message("user", f"用户的原话：{text}\n\n写好的：{draft}")],
                       retries=0, temperature=0, think=False, max_seconds=SECONDS) or {}
    except (LLMTooLong, LLMUnavailable, LLMError):
        return draft
    fixed = str(got.get("text") or "").strip()
    lost = _pairs(draft) & _pairs(text) - _pairs(fixed)  # 用户说过的字眼少了：把他的意思也删了
    if not got.get("made_up") or lost or len(fixed) < len(draft) * SHRINK or blank(fixed):
        return draft
    return fixed
