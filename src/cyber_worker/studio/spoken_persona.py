"""上次说话时页面送来的人格（完整的那句说话方式 + 勤奋度）：存一份，工作室重启后接着用。

它写在每件事开头都一样的那段提示词里。重启后要是用别的话顶替，预热读的就和第一件事用的不是同一段，
模型服务对不上就整段重读：第一件事白等一分多钟。人格后来在别处改过（对不上当时那份）就不用这份旧的。
"""
from __future__ import annotations

import hashlib
import json
from contextlib import suppress
from pathlib import Path

from cyber_worker.engine.chat import NOW_SEP

FILE = "spoken_persona.json"
# 页面拼那句话用到的几项（static/assistant/voice.js personaLine）。只看它们：修为、记录、投票天天在变
_USED = ("name", "typeName", "summary", "gender", "talk", "lively", "emoji", "humor", "reach", "grit", "temper")


def mark_of(stored: dict) -> str:
    """存着的人格的指纹：只看会写进那句话的。"""
    kept = {k: stored.get(k) for k in _USED}
    return hashlib.sha1(json.dumps(kept, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def save(user_data: Path, line: str, grit: int, stored: dict) -> None:
    """说了一句话：完整的说话方式变了才写。「这次：」后面是每次抽的，不存。"""
    fixed = line.split(NOW_SEP, 1)[0].strip()
    if not fixed or not stored:
        return
    path, data = user_data / FILE, {"line": fixed, "grit": grit, "mark": mark_of(stored)}
    with suppress(OSError, ValueError):
        if path.is_file() and json.loads(path.read_text(encoding="utf-8")) == data:
            return
    with suppress(OSError):
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def load(user_data: Path, stored: dict) -> tuple[str, int] | None:
    """（说话方式，勤奋度）；没存过、人格改过了 = None。"""
    try:
        d = json.loads((user_data / FILE).read_text(encoding="utf-8"))
        return (str(d["line"]), int(d["grit"])) if stored and d["mark"] == mark_of(stored) and d["line"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
