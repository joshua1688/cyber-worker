"""帮手（worker）有哪几种：每种一个文件夹，里面一份 WORKER.md，格式和技能一样（开头 YAML + 正文）。

name：小写英文，和文件夹同名；description：它做什么（助手据此决定一句话交给谁、要不要另派一个）；
metadata 里 title（中文名）、icon（一个表情）、occupies（占着什么：programs = 它打开的程序）、parallel（能不能和别的帮手同时干）。
以后加一种（比如剪视频）就加一个文件夹。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).parent / "workers"
DEFAULT = "desktop"


@dataclass(frozen=True)
class WorkerKind:
    key: str
    title: str
    icon: str
    description: str
    body: str = ""
    occupies: str = "programs"
    parallel: bool = True


def _read(path: Path) -> WorkerKind:
    _, head, body = path.read_text(encoding="utf-8").split("---", 2)
    front = yaml.safe_load(head) or {}
    meta = front.get("metadata") or {}
    return WorkerKind(str(front["name"]), str(meta.get("title") or front["name"]), str(meta.get("icon") or ""),
                      str(front.get("description") or "").strip(), body.strip(), str(meta.get("occupies") or "programs"),
                      bool(meta.get("parallel", True)))


class WorkerStore:
    def __init__(self, root: Path = ROOT) -> None:
        self.kinds = {k.key: k for k in (_read(p) for p in sorted(root.glob("*/WORKER.md")))}

    def get(self, key: str) -> WorkerKind:
        return self.kinds.get(key) or self.kinds[DEFAULT]

    def roster(self) -> str:
        """给助手看的一段：有哪几种帮手、各做什么。"""
        return "\n".join(f"- {k.key}（{k.title}）：{k.description}" for k in self.kinds.values())
