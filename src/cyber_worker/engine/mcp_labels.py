"""MCP 工具的中文名字和一句说明（设置页、助手干活时显示）：接上时请模型写一次，存起来。"""
from __future__ import annotations

from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMError, LLMUnavailable, Message

PROMPT = Path(__file__).parent / "prompts" / "mcp_labels.md"
BATCH = 40          # 一次问多少个工具
TITLE_MAX, DESC_MAX = 12, 40


def label(llm: LLM, server: str, tools: list[tuple[str, str]]) -> dict[str, list[str]]:
    """[(工具名, 英文说明)] → {工具名: [中文名字, 一句说明]}；写不出来的不在里面。"""
    out: dict[str, list[str]] = {}
    for i in range(0, len(tools), BATCH):
        part = tools[i:i + BATCH]
        lines = "\n".join(f"- {name}：{' '.join(desc.split())[:300] or '（没有说明）'}" for name, desc in part)
        try:
            raw = ask_json(llm, [Message("system", PROMPT.read_text(encoding="utf-8")),
                                 Message("user", f"服务：{server}\n{lines}")], temperature=0.2, think=False)
        except (LLMUnavailable, LLMError):
            break
        names = {n for n, _ in part}
        for name, words in (raw or {}).items():
            if name in names and isinstance(words, list) and len(words) == 2 and all(isinstance(w, str) for w in words):
                title, desc = words[0].strip()[:TITLE_MAX], words[1].strip()[:DESC_MAX]
                if title:
                    out[name] = [title, desc]
    return out
