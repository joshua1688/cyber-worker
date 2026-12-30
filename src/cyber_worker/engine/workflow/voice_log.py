"""听过的语音说了什么：下次读到同一屏时填回去，不重复点开听。

语音在画面上只看得见谁发的、几秒，两条一样长的分不开，所以连它前面两句一起认。只记在内存里：
重启后已经回过的那些不需要再听，还没回的会重新听一次。
"""
from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, replace

from cyber_worker.engine.ports.monitor import Piece

KEEP = 60  # 每段聊天记最近几条
BEFORE = 2  # 前面几句一起认
NO_WORDS = "（听了，没听出有人说话）"


def _look(p: Piece) -> str:
    return "".join(p.text.split())  # 不带名字：名字有时认不出来


@dataclass(frozen=True)
class _Note:
    before: tuple[str, ...]
    look: str
    heard: tuple[str, ...]


class VoiceLog:
    def __init__(self) -> None:
        self._notes: dict[str, deque[_Note]] = {}  # 监控 → 听过的

    def keep(self, key: str, talk: Sequence[Piece]) -> None:
        notes = self._notes.setdefault(key, deque(maxlen=KEEP))
        for i, p in enumerate(talk):
            note = _Note(tuple(_look(x) for x in talk[max(0, i - BEFORE):i]), _look(p), p.heard)
            if p.heard and note not in notes:
                notes.append(note)

    def fill(self, key: str, talk: Sequence[Piece]) -> list[Piece]:
        """快翻出画面的那一两条看不全前面的话：看得到的部分对得上，而且只有一条听过的对得上，才算是它。"""
        out = []
        for i, p in enumerate(talk):
            if p.unheard:
                seen = tuple(_look(x) for x in talk[max(0, i - BEFORE):i])
                same = {n.heard for n in self._notes.get(key, ()) if n.look == _look(p)
                        and (not seen or n.before[-len(seen):] == seen)}
                if len(same) == 1:
                    p = replace(p, heard=same.pop())
            out.append(p)
        return out
