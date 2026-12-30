"""把「某某那一段」找全开头结尾、凑总长：给 engine/clip_range 接上模型和拼网格图的函数。"""
from __future__ import annotations

from cyber_worker.automation.vision import grid_image
from cyber_worker.engine import clip_range


class ClipRanges:
    """llm()：现在用的模型（设置里换了就跟着换），没接是 None。"""

    def __init__(self, llm) -> None:
        self._llm = llm

    def from_steps(self, what, steps, near, summary):
        return clip_range.from_steps(llm, what, steps, near, summary) if (llm := self._llm()) is not None else None

    def from_frames(self, what, near, duration, grab, stop):
        if (llm := self._llm()) is None:
            return None
        return clip_range.from_frames(llm, what, near, duration, grab, grid_image.compose, stop)

    def locate(self, what, duration, grab, stop):
        return clip_range.locate(llm, what, duration, grab, grid_image.compose, stop) if (llm := self._llm()) is not None else []

    def share(self, what, span, length, duration, grab):
        return clip_range.share(self._llm(), what, span, length, duration, grab, grid_image.compose)
