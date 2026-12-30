"""一件事做到哪了（checkpoint）存在哪。实现：infra/sqlite/checkpoint_store.py（state.db）。"""

from __future__ import annotations

from typing import Protocol


class CheckpointStore(Protocol):
    def put(self, run_id: str, at: float, data: str) -> None:
        """存这件事最新的样子（JSON），旧的那份换掉。at：epoch 秒。"""

    def all(self) -> list[tuple[str, float, str]]:
        """（任务编号, 什么时候存的, 内容），早的在前。"""

    def drop(self, run_id: str) -> None: ...
