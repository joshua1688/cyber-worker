"""帮手栏上的简称（≤4 个字）：从任务短标题压出来。和对话软件给会话起标题一样，后台问一次模型，不截用户原话。"""
from __future__ import annotations

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message

SHORT_MAX = 4
MAX_SECONDS = 15.0

PROMPT = ("给一件事起个最多 4 个字的简称，放在小标签上，一看就知道在做什么（「刷抖音」「看手机」「查地铁」「剪录像」）。"
          "动词开头，不带网址、数字、标点。只回 JSON：{\"short\": \"…\"}")


def clean(text: str) -> str:
    return "".join(c for c in str(text or "") if c.isalnum())


def short_name(llm: LLM, title: str, goal: str = "") -> str:
    """title 本来就够短就直接用；否则问模型。问不出来返回空字符串（调用方保持原来的名字）。"""
    if 0 < len(clean(title)) <= SHORT_MAX:
        return clean(title)
    about = "\n".join(x for x in (f"任务名：{title}" if title else "", f"目标：{goal}" if goal else "") if x)
    if not about:
        return ""
    got = ask_json(llm, [Message("system", PROMPT), Message("user", about)], max_seconds=MAX_SECONDS)
    name = clean((got or {}).get("short", ""))
    return name if 0 < len(name) <= SHORT_MAX else ""
