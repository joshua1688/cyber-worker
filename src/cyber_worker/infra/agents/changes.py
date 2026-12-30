"""一件活前后文件夹里变了什么：动手前记一份，做完一比就知道改了哪些文件，也能退回去。

不管它是用编辑工具改的还是在命令里改的都算得出来，也不要求文件夹是 git 仓库。
"""

from __future__ import annotations

import difflib
import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Collection
from pathlib import Path

from cyber_worker.engine.ports.agents import FileChange

SKIP = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
        ".next", ".gradle", ".idea", ".DS_Store", "Pods", "DerivedData"}
FILE_MAX = 2 << 20      # 这么大以上的文件只看有没有变，不留内容
TOTAL_MAX = 200 << 20   # 一共最多留多少内容
FILES_MAX = 30_000      # 文件再多就不数了
LINES_SHOWN = 60        # 一个文件最多给用户看几行改动（前后带的原文不算）
CONTEXT = 3             # 每处改动前后带几行原文
WIDTH = 400             # 一行最多几个字
KEEP = 50               # 最多留最近几次的，再早的退不回去


class Snapshot:
    """文件夹在某一刻的样子。"""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.marks: dict[str, tuple[int, int]] = {}
        self.data: dict[str, bytes] = {}
        self.whole = True  # 文件没多到数不完
        total = 0
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in SKIP and not os.path.islink(os.path.join(root, d))]
            for name in files:
                full = Path(root, name)
                if name in SKIP or full.is_symlink():
                    continue
                if len(self.marks) >= FILES_MAX:
                    self.whole = False
                    return
                key = full.relative_to(folder).as_posix()
                try:
                    st = full.stat()
                    self.marks[key] = (st.st_size, st.st_mtime_ns)
                    if st.st_size <= FILE_MAX and total + st.st_size <= TOTAL_MAX:
                        self.data[key] = full.read_bytes()
                        total += st.st_size
                except OSError:
                    continue


def _text(data: bytes | None) -> str | None:
    if data is None or b"\0" in data[:4096]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def fill(change: FileChange, left: list[str], right: list[str]) -> None:
    """数加了几行、删了几行，记下给用户看的那几行：(+ / - / 空格是原文 / @ 是中间隔了一段, 内容, 行号)。
    行号：删掉的写原来的，别的写现在的。"""
    for group in difflib.SequenceMatcher(None, left, right).get_grouped_opcodes(CONTEXT):
        if change.lines and change.added + change.removed < LINES_SHOWN:
            change.lines.append(("@", "", 0))
        for tag, a0, a1, b0, b1 in group:
            rows = [(" ", right[i], i + 1) for i in range(b0, b1)] if tag == "equal" else (
                [("-", left[i], i + 1) for i in range(a0, a1)] + [("+", right[i], i + 1) for i in range(b0, b1)])
            for sign, body, n in rows:
                if change.added + change.removed < LINES_SHOWN:
                    change.lines.append((sign, body[:WIDTH], n))
                change.added += sign == "+"
                change.removed += sign == "-"


def compare(before: Snapshot, after: Snapshot) -> list[FileChange]:
    out = []
    names = sorted(before.marks.keys() | after.marks.keys())
    for name in names:
        old, new = before.marks.get(name), after.marks.get(name)
        if old == new:
            continue
        a, b = before.data.get(name), after.data.get(name)
        if old and new and a is not None and a == b:
            continue
        if (old is None and not before.whole) or (new is None and not after.whole):
            continue
        change = FileChange(name, "new" if old is None else "removed" if new is None else "edited")
        left, right = _text(a if old else b""), _text(b if new else b"")
        if left is not None and right is not None:
            fill(change, left.splitlines(), right.splitlines())
        out.append(change)
    made = _ignored(after.folder, [c.path for c in out if c.status == "new"])
    for c in out:
        c.generated = c.path in made
    return out


def _ignored(folder: Path, names: list[str]) -> set[str]:
    """这些新文件里项目写明不算改动的（.gitignore）：跑测试、编译顺带生成的。不是 git 仓库就没有。
    只看新文件：改了本来就有的（比如 .env）照样要让用户看到。"""
    if not names:
        return set()
    try:
        got = subprocess.run(["git", "check-ignore", "--stdin", "-z"], cwd=folder, input="\0".join(names).encode(),
                             capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return set()
    return {x.decode("utf-8", "replace") for x in got.stdout.split(b"\0") if x} if got.returncode == 0 else set()


def _is_undone(info: dict, row: dict) -> bool:
    """一个文件退回了没有；以前存的只记了整次的。"""
    return bool(row.get("undone", info.get("undone")))


class ChangeStore:
    """每次改动前后的内容，退回时用。"""

    def __init__(self, root: Path) -> None:
        self.root = root

    def save(self, before: Snapshot, after: Snapshot, changes: list[FileChange]) -> str:
        key = uuid.uuid4().hex[:12]
        home = self.root / key
        rows = []
        for i, c in enumerate(changes):
            a, b = before.data.get(c.path), after.data.get(c.path)
            kept = (c.status == "new" or a is not None) and (c.status == "removed" or b is not None)
            home.mkdir(parents=True, exist_ok=True)
            if kept and a is not None:
                (home / f"{i}.before").write_bytes(a)
            if kept and b is not None:
                (home / f"{i}.after").write_bytes(b)
            rows.append({"path": c.path, "status": c.status, "kept": kept})
        home.mkdir(parents=True, exist_ok=True)
        (home / "changes.json").write_text(json.dumps({"folder": str(before.folder), "files": rows}, ensure_ascii=False),
                                           encoding="utf-8")
        self._trim()
        return key

    def _trim(self) -> None:
        homes = sorted((p for p in self.root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in homes[KEEP:]:
            shutil.rmtree(old, ignore_errors=True)

    def move(self, key: str, back: bool, only: Collection[str] | None = None) -> tuple[int, list[str]]:
        """back = 退回改动前；否则重新改回去。only = 只动这几个文件；本来就是那样的跳过。
        返回（动了几个文件，没动的文件：后来又被改过或没留下内容）。"""
        home = self.root / key
        if not key.isalnum() or not (home / "changes.json").is_file():
            raise ValueError("这次改动太久了，退不回去")
        info = json.loads((home / "changes.json").read_text(encoding="utf-8"))
        folder = Path(info["folder"])
        count, left = 0, []
        for i, row in enumerate(info["files"]):
            if _is_undone(info, row) == back or (only is not None and row["path"] not in only):
                continue
            full = folder / row["path"]
            now_is, want = home / f"{i}.{'after' if back else 'before'}", home / f"{i}.{'before' if back else 'after'}"
            now = full.read_bytes() if full.is_file() else None
            expected = now_is.read_bytes() if now_is.is_file() else None
            if not row["kept"] or now != expected:
                left.append(row["path"])
                continue
            if want.is_file():
                full.parent.mkdir(parents=True, exist_ok=True)
                mode = full.stat().st_mode if full.is_file() else None
                full.write_bytes(want.read_bytes())
                if mode is not None:
                    full.chmod(mode)
            else:
                full.unlink()  # 内容在 home 里还有一份
            row["undone"] = back
            count += 1
        if count:
            (home / "changes.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        return count, left

    def undone_files(self, key: str) -> list[str] | None:
        """哪几个文件退回了；这次改动已经清掉了回 None。"""
        rows = self._rows(key)
        return None if rows is None else [path for path, _, back in rows if back]

    def undone(self, key: str) -> bool | None:
        """能退的是不是全退回了；这次改动已经清掉了回 None。"""
        rows = self._rows(key)
        if rows is None:
            return None
        able = [back for _, kept, back in rows if kept]
        return bool(able) and all(able)

    def _rows(self, key: str) -> list[tuple[str, bool, bool]] | None:
        """[(文件, 留了内容没有, 退回了没有)]"""
        try:
            info = json.loads((self.root / key / "changes.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return [(r["path"], bool(r["kept"]), _is_undone(info, r)) for r in info["files"]]
