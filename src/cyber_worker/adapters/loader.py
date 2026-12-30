"""加载平台包（应用）：内置的（adapters/<平台>/）加上用户的（user_data/platforms/<平台>/），同名文件用户的优先。

一个平台包就是一个目录，workflows/ 下是录好的工作流。应用能做的事就是这些工作流，不另外声明。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

BUILTIN = Path(__file__).parent  # 内置平台包：adapters/<平台>/


@dataclass(frozen=True)
class PlatformPack:
    name: str  # 平台目录名
    dirs: tuple[Path, ...]  # 用户的在前、内置的在后：同名文件取前面的

    def workflow_paths(self) -> list[Path]:
        """这个应用的所有工作流文件；同名的用户版盖住内置版。"""
        seen: dict[str, Path] = {}
        for d in self.dirs:
            for p in sorted((d / "workflows").glob("*.yaml")):
                if not p.name.endswith(".pages.yaml"):  # 工作流自己的页面锚点文件，不是工作流
                    seen.setdefault(p.name, p)
        return list(seen.values())


def load_packs(user_root: Path, builtin_root: Path = BUILTIN) -> dict[str, PlatformPack]:
    """所有平台包：平台目录名 → PlatformPack。有 workflows/ 的目录才算。"""
    def found(root: Path) -> set[str]:
        return {d.name for d in root.iterdir() if (d / "workflows").is_dir()} if root.is_dir() else set()

    user, builtin = found(user_root), found(builtin_root)
    return {name: PlatformPack(name, tuple(r / name for r, names in ((user_root, user), (builtin_root, builtin))
                                           if name in names))
            for name in sorted(user | builtin)}
