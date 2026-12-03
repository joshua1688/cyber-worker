"""聊天记录落盘（session persistence）：助手窗里的记录、模型记得的最近几轮、正在做的事，重启后接着用。

每记一条就整份写一次（原子替换：先写临时文件再改名，写到一半断电也不会坏）。
时间是程序启动以来的秒数（monotonic），重启后从头算：读回来时整体平移到「现在」之前，先后和间隔不变。
上次正做到一半的事（重启打断了）读回来时变成助手的一句话，告诉你哪件没做完。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import suppress
from pathlib import Path

log = logging.getLogger(__name__)

VERSION = 1

CUT_OFF = "上次「{text}」做到一半，程序重启打断了，没做完。要接着做就跟我再说一声。"


class ChatLog:
    """一个 JSON 文件：{version, mono, transcript, history, active}。"""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()  # 几个帮手同时做完：一个一个写

    def save(self, transcript: list[dict], history: list[tuple[str, str]], active: list[dict]) -> None:
        data = {"version": VERSION, "mono": time.monotonic(), "transcript": transcript,
                "history": [list(x) for x in history], "active": active}
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
                os.replace(tmp, self.path)
            except (OSError, TypeError, ValueError) as e:  # 写不了只少了落盘，聊天照常
                log.warning("聊天记录没存上：%s", e)

    def load(self) -> tuple[list[dict], list[tuple[str, str]]]:
        """读回来：(聊天记录, 最近几轮)。时间平移到现在之前；打断的事变成一句提醒放在最后。坏了、没有就是空的。"""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return [], []
        if not isinstance(data, dict) or data.get("version") != VERSION:
            return [], []
        shift = time.monotonic() - 1 - float(data.get("mono") or 0)
        transcript = []
        for e in data.get("transcript") or []:
            if not isinstance(e, dict) or e.get("kind") == "active":
                continue
            e = {**e, "at": float(e.get("at") or 0) + shift}
            if "end" in e:
                with suppress(TypeError, ValueError):
                    e["end"] = float(e["end"]) + shift
            transcript.append(e)
        history = [(str(x[0]), str(x[1])) for x in data.get("history") or [] if isinstance(x, list) and len(x) == 2]
        for a in data.get("active") or []:  # 重启时正在做的：说一句哪件没做完，模型也记得
            text = str((a or {}).get("text") or "").strip()
            if text:
                note = CUT_OFF.format(text=text[:40] + ("…" if len(text) > 40 else ""))
                transcript.append({"kind": "reach", "text": note, "at": time.monotonic() - 0.5})
                history.append(("", note))
        return transcript, history
