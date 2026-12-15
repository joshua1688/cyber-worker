"""MCP 服务器的配置：user_data/mcp.json，通用的 mcpServers 格式（command / args / env，或 url / headers），
另加几项自己的：title（给人看的名字）、icon（图标库里的名字）、catalog（从常用清单加的哪一项）、
disabled（整个关掉）、disabledTools（关掉的工具）、labels（工具的中文名字和说明，工具名 → [名字, 说明]）。"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

OURS = ("title", "icon", "catalog", "disabled", "disabledTools", "labels")  # 不属于标准格式的几项


def load(path: Path) -> dict[str, dict]:
    """服务器编号 → 配置；没有文件或坏了 = 空。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    return {str(k): dict(v) for k, v in (servers or {}).items() if isinstance(v, dict)}


def save(path: Path, servers: dict[str, dict]) -> None:
    """整份写回（先写临时文件再换上）。里面可能有令牌：只让自己读写。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"mcpServers": servers}, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def standard(spec: dict) -> dict:
    """只留标准格式的部分（连接用）。"""
    return {k: v for k, v in spec.items() if k not in OURS}


def slug(name: str, taken: set[str] | dict) -> str:
    """服务器编号：英文小写、数字、横线；重名加 -2、-3。"""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "server"
    key, n = base, 2
    while key in taken:
        key, n = f"{base}-{n}", n + 1
    return key
