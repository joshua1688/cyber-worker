"""闲聊的短路：只带很短的说明问一次模型。是闲聊、提问就直接回答；要操作电脑或拿不准，返回 None，走完整的规划。

完整的规划每次要带上技能、工具和做事原则（约 6000 个词），只是问一句「你是谁」也要读完才开口；
这里只带几百个词，快得多。判断不清时一律回到完整的规划：宁可慢一点，也不把要动手的事当成闲聊。
"""

from __future__ import annotations

import datetime
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

PROMPT = Path(__file__).parent / "prompts" / "chat.md"
IDENTITY = Path(__file__).parent / "prompts" / "identity.md"
ANSWER_MAX = 400  # 闲聊的回答不该太长：太长多半不是闲聊


def quick_chat(llm: LLM, text: str, history: tuple = (), persona: str = "", memory: tuple[str, ...] = ()) -> str | None:
    """返回给用户的回答；要动手、拿不准、模型答不上来都返回 None。"""
    identity = IDENTITY.read_text(encoding="utf-8").split("\n\n")[0]  # 只要第一段：它是谁
    parts = [identity, PROMPT.read_text(encoding="utf-8").strip()]
    if persona:
        parts.append("## 说话风格\n" + persona)
    if memory:
        parts.append("## 关于用户（用户自己说过的）\n" + "\n".join(f"- {m}" for m in memory))
    lines = []
    if history:
        lines.append("之前的对话：")
        lines += [f"- 用户：{said}\n  助手：{answer}" for said, answer in history]
    now = datetime.datetime.now()
    lines.append(f"现在：{now:%Y-%m-%d} 星期{'一二三四五六日'[now.weekday()]} {now:%H:%M}")
    lines.append(f"用户这句：{text}")
    raw = ask_json(llm, [Message("system", "\n\n".join(parts)), Message("user", "\n".join(lines))],
                   temperature=0.3, think=False)
    if not raw or raw.get("route") != "chat":
        return None
    answer = " ".join(str(raw.get("answer") or "").split())
    return answer if 0 < len(answer) <= ANSWER_MAX else None
