"""它这一步要改哪几行：把它发来的改动（ACP 的 diff）放回真文件里找到位置，行号和前后几行原文才对得上。

Codex 给的是整个文件，Claude Code 只给改的那一小段：一律拿那一段去电脑上的文件里找，找不到、找到好几处就不写行号。
"""

from __future__ import annotations

from pathlib import Path

from cyber_worker.engine.ports.agents import FileChange
from cyber_worker.infra.agents.changes import FILE_MAX, fill

Piece = tuple[str, str]  # （原来的一段, 改成的一段）


def pieces_of(u: dict) -> dict[str, list[Piece]]:
    """这条更新里带的改动，按文件归到一起。"""
    out: dict[str, list[Piece]] = {}
    for c in u.get("content") or []:
        if isinstance(c, dict) and c.get("type") == "diff" and c.get("path"):
            out.setdefault(str(c["path"]), []).append((str(c.get("oldText") or ""), str(c.get("newText") or "")))
    return out


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8") if path.stat().st_size <= FILE_MAX else None
    except (OSError, UnicodeDecodeError):
        return None


def _swap(text: str, pairs: list[Piece]) -> str | None:
    """一段段换过去；有一段找不到、或者不止一处就是对不上。"""
    for find, put in pairs:
        if not find or text.count(find) != 1:
            return None
        text = text.replace(find, put)
    return text


def _whole(path: Path, pieces: list[Piece], done: bool) -> tuple[str, str] | None:
    """整个文件改之前、改之后的样子；对不上位置回 None。"""
    if len(pieces) == 1 and not pieces[0][0]:
        return pieces[0]  # 新写一个文件：给的就是全文
    text = _read(path)
    if text is None:
        return None
    if done:  # 已经改完了：电脑上的是改之后的，倒着换回去
        before = _swap(text, [(new, old) for old, new in reversed(pieces)])
        return None if before is None else (before, text)
    after = _swap(text, pieces)
    return None if after is None else (text, after)


def change_of(path: str, pieces: list[Piece], done: bool, folder: Path | None = None) -> FileChange:
    change = FileChange(path, "edited")
    full = _whole((folder or Path()) / path, pieces, done)
    if full is not None:
        fill(change, full[0].splitlines(), full[1].splitlines())
        return change
    for old, new in pieces:
        fill(change, old.splitlines(), new.splitlines())
    change.lines = [(sign, text, 0) for sign, text, _ in change.lines]
    return change


def numbered(change: FileChange) -> bool:
    return any(n for _, _, n in change.lines)
