"""评论、发帖、朋友圈的成稿接到助手上：用存着的人格、用户最近改过的草稿，交给写作模块（engine/voice/compose）。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace

from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.voice.compose import Brief, Composed, compose

log = logging.getLogger(__name__)


def composer(llm: Callable, persona: Callable, edits: Callable[[], tuple],
             tricks: Callable[[], tuple[str, ...]] = tuple) -> Callable:
    """(Brief, 图片字节) -> Composed | None。模型没接、连不上都当写不出来（助手照实说）。"""

    def write(brief: Brief, images: tuple[bytes, ...]) -> Composed | None:
        model = llm()
        if model is None or not getattr(model, "model", ""):
            return None
        try:
            return compose(model, persona(), replace(brief, tricks=tricks()), images, edits())
        except (LLMError, LLMUnavailable, LLMTooLong) as e:
            log.warning("文案没写出来（%s）：%s: %s", brief.platform, type(e).__name__, e)
            return None

    return write
