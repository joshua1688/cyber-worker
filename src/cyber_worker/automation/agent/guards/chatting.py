"""看出模型在一句一句地来回聊（打字 → 发送 → 再打字 → 再发送）：提醒它换成 chat_along，一次。"""
from __future__ import annotations

import re

SENT_TIMES = 2  # 打字又发出去这么多次就提醒
SEND = re.compile(r"(?:发送|發送|傳送|送出|发出|send)(?:（.*）)?", re.I)
NOTE = ("提醒：你在一句一句地打字、发送。要是用户让你跟对方连着聊，现在就用 chat_along 接着聊：来一句回一句，快得多"
        "（rounds 写还剩几句）；不是在聊天就不用管这条")


class OneByOne:
    """数打了字又发出去几次。填表（打字、点下一格）和用 chat_along 都不算。"""

    def __init__(self) -> None:
        self.sent = 0
        self.typed = False
        self.told = False

    def acted(self, tool: str, args: dict, seen: tuple) -> None:
        if tool == "chat_along":
            self.told = True
            return
        labels = dict(seen)
        steps = [(str(x.get("tool")), x.get("args") or {}) for x in args.get("list") or [] if isinstance(x, dict)] \
            if tool == "steps" else [(tool, args)]
        for name, a in steps:
            if name == "type":
                self.typed = True
            elif self.typed and (
                    (name == "press_key" and str(a.get("key") or "").lower() in ("enter", "return"))
                    or (name == "click" and SEND.fullmatch(str(labels.get(a.get("target")) or a.get("target") or "").strip()))):
                self.sent, self.typed = self.sent + 1, False

    def note(self) -> str:
        if self.told or self.sent < SENT_TIMES:
            return ""
        self.told = True
        return NOTE
