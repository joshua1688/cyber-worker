"""录像保留策略（retention）：只按总容量，超了从最旧的录像删起。
目录结构 <root>/<YYYY-MM-DD>/<名字>.{mp4,json,jpg}。"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

SIDECARS = (".json", ".jpg", ".trace.json", ".prompts.json.gz", ".watch.json")  # 元数据、封面、过程记录（run_trace）、观看数据
STALE = 30 * 60  # 没有元数据、这么久没再写的录像：中途断掉的残片（录到一半工作室退出），清理时删掉


def _day(p: Path) -> dt.date | None:
    try:
        return dt.date.fromisoformat(p.name)
    except ValueError:
        return None


def prune(root: Path, max_bytes: int) -> list[Path]:
    """返回删掉的路径。max_bytes：录像总大小上限，超了从最旧的删起。"""
    removed: list[Path] = []
    if not root.is_dir():
        return removed
    now = dt.datetime.now().timestamp()
    for v in (v for d in root.iterdir() if d.is_dir() and _day(d) for v in d.glob("*.mp4")):
        if not v.with_suffix(".json").exists() and now - v.stat().st_mtime > STALE:
            for f in [v] + [v.with_suffix(s) for s in SIDECARS]:
                if f.exists():
                    f.unlink()
                    removed.append(f)
    videos = sorted((v for d in root.iterdir() if d.is_dir() and _day(d) for v in d.glob("*.mp4")),
                    key=lambda v: v.stat().st_mtime)
    total = sum(v.stat().st_size for v in videos)
    for v in videos:
        if total <= max_bytes:
            break
        total -= v.stat().st_size
        for f in [v] + [v.with_suffix(s) for s in SIDECARS]:
            if f.exists():
                f.unlink()
                removed.append(f)
    for d in root.iterdir():
        if d.is_dir() and _day(d) and not any(d.iterdir()):
            d.rmdir()
    return removed
