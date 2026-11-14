"""记忆、经验的存储接口：engine 只认它，具体存在哪（state.db）由 infra 实现。"""

from __future__ import annotations

from typing import Protocol


class RecordStore(Protocol):
    """记忆、经验这类程序运行时写的数据：整份读、整份写（量小），换存储不改业务逻辑。"""

    def load(self, key: str = "") -> list[dict]: ...
    def save(self, items: list[dict], key: str = "") -> None: ...
    def names(self) -> list[str]: ...
    def delete(self, key: str = "") -> None: ...  # 整份不要了，names() 里也不再有它
