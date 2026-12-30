"""聊天记录（助手窗里的每一条）存在哪。实现：infra/sqlite/transcript_store.py（state.db）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Entry:
    id: str
    at: float  # 什么时候说的（epoch 秒）：排先后用
    data: str  # 这一条的内容（JSON）


class TranscriptStore(Protocol):
    def put(self, entries: list[Entry], state: str | None = None) -> None:
        """写这几条（同编号的覆盖）；state：最近几轮对话、正在做的事（JSON），和记录一起写。"""

    def page(self, before: str = "", limit: int = 30) -> list[Entry]:
        """before 那一条之前最近的 limit 条，早的在前；before 空 = 最新的。那一条没了（清空过）返回空。"""

    def containing(self, text: str) -> list[Entry]:
        """内容里有这段字的（按 JSON 原文找），早的在前。"""

    def firsts(self, skip: str = "") -> list[tuple[str, float]]:
        """每一天（本地时间）最早那条的 (编号, 时间)，早的在前。skip：这一种（kind）不算。"""

    def state(self) -> str: ...

    def clear(self) -> None:
        """清空：先藏起来（undo_clear 能放回），更早一次清空藏着的这时真正删掉。"""

    def undo_clear(self) -> None: ...

    def purge(self) -> None:
        """藏着的真正删掉（不能再撤销了）。"""
