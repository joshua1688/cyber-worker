"""连着聊天时想下一句：接上当前的模型和存着的人格。"""
from __future__ import annotations

from collections.abc import Callable

from cyber_worker.engine import chat_along
from cyber_worker.engine.ports.llm import LLMCancelled, LLMError, LLMUnavailable


def thinker(llm: Callable, persona: Callable) -> Callable:
    """(怎么聊, 画面, 前面聊的, closing 该收尾了, own 右边新冒出来的) -> Move | None。叫停了照常往外抛，别的错当没有结论。"""

    def think(how: str, lines, log, **now):
        model = llm()
        if model is None or not getattr(model, "model", ""):
            return None
        try:
            return chat_along.think(model, persona(), how, lines, log, **now)
        except LLMCancelled:
            raise
        except (LLMError, LLMUnavailable):
            return None

    return think
