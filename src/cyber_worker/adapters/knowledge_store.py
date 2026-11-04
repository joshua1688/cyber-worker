"""每个程序一份说明书（adapters/knowledge/*.md）：是什么、电脑上的界面、功能，只写事实。用到才给模型，每次最多几份。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).parent / "knowledge"
MAX_ENTRIES = 3


@dataclass(frozen=True)
class Entry:
    display: str
    aliases: tuple[str, ...]
    body: str


def _read(path: Path) -> Entry:
    _, head, body = path.read_text(encoding="utf-8").split("---", 2)
    meta = yaml.safe_load(head)
    return Entry(str(meta["display"]), tuple(str(a) for a in meta["aliases"]), body.strip())


class KnowledgeStore:
    def __init__(self, root: Path = ROOT) -> None:
        self.entries = [_read(p) for p in sorted(root.glob("*.md"))]

    def match(self, text: str) -> tuple[Entry, ...]:
        """这句话和已做的步骤里提到了哪些程序。"""
        low = text.casefold()
        return tuple(e for e in self.entries if any(a.casefold() in low for a in e.aliases))[:MAX_ENTRIES]
