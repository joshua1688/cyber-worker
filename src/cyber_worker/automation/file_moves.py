"""搬文件、改名：先把每一条都看一遍再动手，从不盖掉已有的，做完能原样搬回去。"""
from __future__ import annotations

import shutil
from collections.abc import Callable, Sequence
from pathlib import Path


def _same(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)
    except OSError:
        return False


def move_all(folder: Path, moves: Sequence[tuple[str, str]], refused: Callable[[Path], str],
             ) -> tuple[list[tuple[Path, Path]], list[str], list[Path]]:
    """moves：(原来的, 新的)，都相对 folder（写完整路径也行）；新的以 / 结尾就是放进那个文件夹、名字不变。
    refused(路径) → 不能碰的原因。返回（搬好的, 没搬的和原因, 新建的文件夹）。"""
    todo, failed = [], []
    for a, b in moves:
        src, dst = folder / Path(a).expanduser(), folder / Path(b).expanduser()
        if b.endswith("/") or (dst.is_dir() and not _same(src, dst)):
            dst = dst / src.name
        why = refused(src) or refused(dst) or ("" if src.exists() else "没有这个文件")
        if not why and src.is_file() and src.suffix.lower() != dst.suffix.lower():
            why = f"新名字的后缀不是 {src.suffix or '（原来没有后缀）'}，改了会打不开"
        if why:
            failed.append(f"{a}：{why}")
        elif src != dst:
            todo.append((src, dst))
    done: list[tuple[Path, Path]] = []
    made: list[Path] = []
    while todo:  # 目标正被另一条要搬走的占着：先搬那一条
        later = []
        for src, dst in todo:
            if dst.exists() and not _same(src, dst):
                later.append((src, dst))
                continue
            made += [p for p in (dst.parent, *dst.parent.parents) if not p.exists()]
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
            except OSError as e:
                failed.append(f"{src.name}：{e.strerror or e}")
                continue
            done.append((src, dst))
        if len(later) == len(todo):
            failed += [f"{src.name}：那里已经有「{dst.name}」了，没盖掉它" for src, dst in later]
            break
        todo = later
    return done, failed, made


def put_back(done: Sequence[tuple[Path, Path]], made: Sequence[Path]) -> int:
    """原样搬回去（后搬的先回），新建的空文件夹收掉。返回搬回了几个。"""
    n = 0
    for src, dst in reversed(done):
        if dst.exists() and (not src.exists() or _same(src, dst)):
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(src))
            n += 1
    for folder in sorted(set(made), key=lambda p: -len(p.parts)):
        try:
            folder.rmdir()  # 里面又放了东西的删不掉，留着
        except OSError:
            continue
    return n
