"""给助手要说的一句话配表情包（不只是闲聊）：话已经写好了（干活时回你插的话……），再问一次「这句要不要配张图、
什么表情、图上写什么」，交给和闲聊同一套的找图规矩（sticker_of：按模型要的意思在库里找，不学用户说话、温顺的不发凶的、
用户难过只发安慰的）。多常配由调用的一方按「表情」那一档决定（没轮到就不问）。问不到、不配都原样返回这句话。
"""

from __future__ import annotations

from collections.abc import Callable

from cyber_worker.engine.chat import GENTLE, STICKER_TEXT_MAX, no_emoji, put_mark, sticker_of, style_block, without_said
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMTooLong, LLMUnavailable, Message
from cyber_worker.engine.voice.humanize import place_sticker

WAIT = 20  # 秒：配图是顺带的，等不到就不配

REACT = ("你正要回用户一句话。用户刚说：「{said}」\n你要回的：「{line}」\n"
         "这句可以配一张表情包，像真人聊天时随手甩一张图：是你自己这一刻的态度和反应，跟你要回的这句同一个立场，"
         "不学用户说话、不复述原话。对方难过、累了、在说正事，或者这句是正经的交代，就不配。\n"
         "配就想好图：face = 图上该是什么表情、动作（几个字），"
         f"text = 图上写的字（你的反应，表情包口吻，不超过 {STICKER_TEXT_MAX} 个字，"
         "不重复这句话里的意思），where = 图放哪（开头 / 中间 / 结尾）。feel 填用户那句的情绪，"
         "从「开心 平常 斗嘴 生气 累 难过 受挫 害怕」选一个。\n"
         "只回 JSON：{{\"feel\": …, \"sticker\": {{\"face\": …, \"text\": …, \"where\": …}} 或 null}}")


def sticker_for(llm: LLM, line: str, said: str, persona: str,
                find: Callable[[str], list[dict]] | None) -> tuple[str, dict | None]:
    """(这句话：配了图就在图的位置放 [表情包]，图上说过的意思和 emoji 从话里去掉, 挑中的图 {item, text} 或 None)。"""
    if find is None or not line.strip():
        return line, None
    asked = [Message("user", REACT.format(said=said, line=line))]
    if persona:
        asked.insert(0, Message("system", style_block(persona)))
    try:
        raw = ask_json(llm, asked, temperature=0.3, think=False, max_seconds=WAIT)
    except (LLMTooLong, LLMUnavailable):
        return line, None
    if not isinstance(raw, dict):
        return line, None
    pick = sticker_of(raw, find, said, gentle_only=GENTLE in persona)
    if pick is None:
        return line, None
    text = place_sticker(put_mark(no_emoji(line), raw.get("sticker")), True)  # 配了表情包，字里不再带 emoji（和闲聊一样）
    if pick["text"]:
        text = without_said(text, pick["text"]) or text
    return text, pick
