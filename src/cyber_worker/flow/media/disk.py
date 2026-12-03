"""视频放的那块磁盘还剩多少（free disk space）：快满时提醒，下载前看放不放得下。

level：ok 不用管；low 剩得不多（页面上露出磁盘那一段，黄色）；full 快没了（红色，助手和视频页提醒挑几个删）。
"""
from __future__ import annotations

import shutil
from pathlib import Path

GB = 1 << 30
LOW = 20 * GB      # 剩不到这么多：露出来，黄色
FULL = 5 * GB      # 剩不到这么多：红色，提醒
RESERVE = 1 * GB   # 下载完至少还留这么多给系统和别的程序


def usage(path: Path) -> tuple[int, int]:
    """path 所在磁盘的 (剩余, 总共) 字节（path 还没建出来就看它最近的上级）。"""
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    u = shutil.disk_usage(p)
    return u.free, u.total


def free(path: Path) -> int:
    return usage(path)[0]


def level(free_bytes: int) -> str:
    return "full" if free_bytes < FULL else "low" if free_bytes < LOW else "ok"


def fits(need: int, free_bytes: int) -> bool:
    """还要写 need 字节，写完还能留出 RESERVE。"""
    return need + RESERVE <= free_bytes
