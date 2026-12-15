"""录像归类（topic classification）：助手的任务录像按「做的哪类事」归到 2～4 字的类别（发朋友圈、查天气……），
视频页按类别筛。已有的类别交给模型优先沿用，同一类事共用一个名字。"""
from __future__ import annotations

import re
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMUnavailable, Message

PROMPT = Path(__file__).parent / "prompts" / "recording_topic.md"
TOPIC_MIN, TOPIC_MAX = 2, 6   # 类别名的字数（要 2～4 个字，多给两个字的余地）
KNOWN_MAX = 60                # 已有的类别最多给这么多个（按用得多的排）
TITLE_MAX = 80                # 一条录像的说法最多给这么多字
_JUNK = re.compile(r"[\s\"'“”‘’「」『』《》【】（）()\[\]<>,，.。!！?？:：;；、/\\|]+")


def clean(value) -> str:
    """模型给的一个类别 → 能用的名字；不像类别（太短、太长、带网址数字）→ 空。"""
    name = _JUNK.sub("", str(value or ""))
    if not TOPIC_MIN <= len(name) <= TOPIC_MAX or re.search(r"\d|https?|www", name):
        return ""
    return name


def categorize(llm: LLM | None, titles: list[str], known: list[str]) -> list[str]:
    """每条录像的类别（和 titles 一一对应，起不出来的是空）。模型不在、连不上、回答对不上条数 → 全空。"""
    if llm is None or not titles:
        return [""] * len(titles)
    system = PROMPT.read_text(encoding="utf-8").strip().format(known="、".join(known[:KNOWN_MAX]) or "（还没有）")
    lines = "\n".join(f"{i}. {t.strip()[:TITLE_MAX]}" for i, t in enumerate(titles, 1))
    try:
        raw = ask_json(llm, [Message("system", system), Message("user", lines)], temperature=0.2)
    except LLMUnavailable:
        return [""] * len(titles)
    got = raw.get("topics") if isinstance(raw, dict) else None
    if not isinstance(got, list) or len(got) != len(titles):
        return [""] * len(titles)
    same = {k.casefold(): k for k in known}  # 写法只差大小写的：用已有的那个
    return [same.get(clean(v).casefold(), clean(v)) for v in got]
