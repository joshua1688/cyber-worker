"""录像保留策略（retention）：按天数删日期目录，再按总容量从最旧的文件删起。
目录结构 <root>/<YYYY-MM-DD>/<名字>.{mp4,json,jpg}。"""
from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

SIDECARS = (".json", ".jpg")
STALE = 30 * 60  # 没有元数据、这么久没再写的录像：中途断掉的残片（录到一半工作室退出），清理时删掉


def _day(p: Path) -> dt.date | None:
    try:
        return dt.date.fromisoformat(p.name)
    except ValueError:
        return None


def prune(root: Path, keep_days: int, max_bytes: int, today: dt.date | None = None) -> list[Path]:
    """返回删掉的路径。keep_days：今天算第 1 天，超过的日期目录整个删除。max_bytes：剩下的录像总大小上限。"""
    today = today or dt.date.today()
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
    days = sorted((d for d in root.iterdir() if d.is_dir() and _day(d)), key=_day)
    for d in days:
        if (today - _day(d)).days >= keep_days:
            shutil.rmtree(d, ignore_errors=True)
            removed.append(d)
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
