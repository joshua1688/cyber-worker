"""在电脑上找用户的文件：不用知道放在哪。

Mac 问系统一直维护着的文件索引（Spotlight，零点几秒）；别的系统、索引没开的盘，就把文件夹走一遍。
聊天软件收到的文件存在它自己的文件夹里，索引不收，单独走（要「完全磁盘访问权限」）。
名字对不上时，Mac 再按文件里写的字找一次。能不能读由调用的一方按同一套规矩筛。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path

from cyber_worker.automation import archives, user_places
from cyber_worker.automation.file_wanted import KINDS, Wanted, received

INDEX_SEC = 8.0     # 问系统索引最多等多久
WALK_SEC = 8.0      # 一个个文件夹走最多走多久
DAY = 86400.0
ARCHIVES = "压缩包"
PACKED_MAX, PACKED_SEC = 60, 3.0  # 最多翻最近几个压缩包、翻多久
SKIP = frozenset({"Library", "AppData", "node_modules", "__pycache__", "site-packages"})  # 程序自己放东西的地方
# 网站导出来的数据：直接放在这几个文件夹里的才算，别处的多半是代码、软件自己的
EXPORTED, LOOSE_IN = (".json", ".xml", ".html", ".htm"), ("downloads", "desktop", "documents", "下载", "桌面", "文稿", "文档")
EXPORTED_MAX, EXPORTED_HEAD = 30, 400_000  # 最多翻最近几个、每个看开头多少字节
BUNDLES = (".app", ".photoslibrary", ".bundle", ".framework")  # 看着是一个文件、其实是文件夹：里面的不算用户的文件


@dataclass
class Found:
    files: list[Path] = field(default_factory=list)  # 最近的在前
    locked: tuple[str, ...] = ()                     # 没有权限、没看成的（聊天软件）


def _plain(parts: tuple[str, ...]) -> bool:
    """不在隐藏的、程序自己存东西的地方。"""
    return bool(parts) and not any(x.startswith(".") or x in SKIP for x in parts) \
        and not any(x.lower().endswith(BUNDLES) for x in parts[:-1])


def _index(root: Path, *query: str) -> list[Path] | None:
    """问系统索引：root 里有哪些。这台电脑没有、没答上来是 None。"""
    if sys.platform != "darwin":
        return None
    try:
        got = subprocess.run(["mdfind", "-0", "-onlyin", str(root), *query], capture_output=True, timeout=INDEX_SEC)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return [Path(os.fsdecode(x)) for x in got.stdout.split(b"\0") if x] if got.returncode == 0 else None


def _indexed(disk: Path) -> bool:
    """这个盘系统有没有建索引：刚插上的 U 盘多半没有。"""
    try:
        said = subprocess.run(["mdutil", "-s", str(disk)], capture_output=True, text=True, timeout=INDEX_SEC).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "Indexing enabled" in said


def _query(want: Wanted) -> str:
    """要找的写成索引的查询。"""
    parts = []
    for w in want.words:
        safe = "".join(f"\\{c}" if c in '\\"*' else c for c in w)
        parts.append(f'kMDItemFSName == "*{safe}*"cd')
    if want.either and parts:
        parts = ["(" + " || ".join(parts) + ")"]
    if want.kind:
        parts.append("(" + " || ".join(f'kMDItemFSName == "*{x}"c' for x in KINDS[want.kind]) + ")")
    if want.days:
        since = f"$time.now(-{int(want.days * DAY)})"
        parts.append(f"(kMDItemFSContentChangeDate >= {since} || kMDItemDateAdded >= {since})")
    return " && ".join(parts) or 'kMDItemFSName == "*"'


def _walk(root: Path) -> Iterable[Path]:
    until = time.monotonic() + WALK_SEC
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP]
        yield from (Path(folder) / x for x in [*dirs, *files])
        if time.monotonic() > until:
            return


def _newest(found: Iterable[Path], days: int = 0) -> list[Path]:
    """最近的在前。存下来的文件常常留着原来的修改时间，所以也看它什么时候放到这里的。"""
    since, dated = time.time() - days * DAY if days else 0.0, []
    for p in dict.fromkeys(found):
        try:
            st = p.stat()
        except OSError:  # 索引里还记着，文件已经没了
            continue
        when = max(st.st_mtime, st.st_ctime if days else 0.0)
        if when >= since:
            dated.append((when, p))
    return [p for _, p in sorted(dated, key=lambda x: -x[0])]


def _received_in(folder: Path, want: Wanted, allowed: Callable[[Path], bool]) -> list[Path]:
    """一个聊天软件的文件夹里收到、存下的文件。"""
    return [p for p in _walk(folder) if want.fits(p.as_posix()) and _plain(p.relative_to(folder).parts)
            and allowed(p) and p.is_file() and received(p.as_posix(), p.stat().st_size)]


def find(want: Wanted, home: Path, allowed: Callable[[Path], bool] = lambda _p: True) -> Found:
    """名字、来源、种类、时间都对得上的文件和文件夹。"""
    if not want:
        return Found()
    hits: list[Path] = []
    for root in [home, *user_places.disks()]:
        got = _index(root, _query(want)) if root == home or _indexed(root) else None
        hits += [p for p in (_walk(root) if got is None else got) if want.fits(p.as_posix()) and p.is_relative_to(root)
                 and _plain(p.relative_to(root).parts) and allowed(p)]
    folders, locked = user_places.chat_folders(home)
    if folders:
        with ThreadPoolExecutor(len(folders)) as pool:
            hits += [p for got in pool.map(lambda f: _received_in(f, want, allowed), folders) for p in got]
    return Found(_newest(hits, want.days), locked)


def packed(want: Wanted, home: Path, allowed: Callable[[Path], bool] = lambda _p: True) -> list[Path]:
    """名字对不上时：最近的压缩包里有这几个字的。"""
    boxes = find(Wanted((), want.places, ARCHIVES, 0), home, allowed).files if want.words else []
    until, out = time.monotonic() + PACKED_SEC, []
    for p in boxes[:PACKED_MAX]:
        if time.monotonic() > until:
            break
        if p.suffix.lower() in archives.KINDS and p.is_file() and archives.says(p, want.words):
            out.append(p)
    return out


def exported(want: Wanted, home: Path, allowed: Callable[[Path], bool] = lambda _p: True) -> list[Path]:
    """网站导出来的数据（json、网页），里面写着这几个字的：系统索引不记它们的内容，自己翻最近的几个。"""
    if not want.words or want.kind:
        return []
    got: list[Path] = []
    for folder in (home / "Downloads", home / "Desktop", home / "Documents"):
        with suppress(OSError):  # 没有这个文件夹、没给看
            got += folder.iterdir()
    loose = [p for p in got if p.suffix.lower() in EXPORTED and not p.name.startswith(".")
             and replace(want, words=()).fits(p.as_posix()) and allowed(p)]
    out = []
    for p in _newest(loose)[:EXPORTED_MAX]:
        try:
            with p.open("rb") as f:
                text = f.read(EXPORTED_HEAD).decode("utf-8", "ignore").casefold()
        except OSError:
            continue
        if all(w in text for w in want.words):
            out.append(p)
    return out


def written_inside(want: Wanted, home: Path, allowed: Callable[[Path], bool] = lambda _p: True) -> list[Path]:
    """名字对不上时：里面写着这几个字的（要系统的索引，只有 Mac 有）。"""
    said = " ".join('"' + w.replace('"', "") + '"' for w in want.words)
    rest = Wanted((), want.places, want.kind or "文档", 0)  # 不说种类时只要文档：网页缓存、代码里也常有这几个字
    got = _newest(p for p in (_index(home, said) or [] if said else []) if p.is_relative_to(home)
                  and _plain(p.relative_to(home).parts) and rest.fits(p.as_posix()) and allowed(p))
    return sorted(got, key=lambda p: p.parent.name.casefold() not in LOOSE_IN)  # 直接放在外面的在前，项目、资料包深处的在后
