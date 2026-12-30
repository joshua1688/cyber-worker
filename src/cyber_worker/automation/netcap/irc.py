"""IRC 文本消息（RFC 1459 / IRCv3 带标签）→ 谁说了什么。Twitch 等直播的聊天就是网页里走 WebSocket 的 IRC。

一行一条：「@标签 :发送者 命令 参数 :正文」。PRIVMSG 是说话；USERNOTICE 是订阅、送礼、带人来这些事，
标签 msg-id 说是哪种。显示名先用标签 display-name，没有就用发送者的昵称；时间用标签里的发送时间（毫秒）。"""

from __future__ import annotations

import re
from datetime import datetime

_COMMAND = re.compile(r"^(?:@\S+ )?(?::\S+ )?(?:[A-Z]+|\d{3})(?: |$)")
_NOTICE_KINDS = (("gift", "礼物"), ("bits", "礼物"), ("sub", "关注"), ("raid", "进场"))


def looks_like(text: str) -> bool:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return bool(lines) and all(_COMMAND.match(ln) for ln in lines[:3])


def _unescape(v: str) -> str:
    """IRCv3 标签值的转义：\\s 空格、\\: 分号、\\\\ 反斜杠。"""
    out, i = [], 0
    while i < len(v):
        if v[i] == "\\" and i + 1 < len(v):
            out.append({"s": " ", ":": ";", "\\": "\\", "r": "\r", "n": "\n"}.get(v[i + 1], v[i + 1]))
            i += 2
        else:
            out.append(v[i])
            i += 1
    return "".join(out)


def parse(line: str) -> tuple[dict[str, str], str, str, list[str]]:
    """一行 → (标签, 发送者, 命令, 参数)；最后一个参数是「:」后的整段正文。"""
    tags: dict[str, str] = {}
    rest = line.rstrip("\r\n")
    if rest.startswith("@"):
        raw, _, rest = rest[1:].partition(" ")
        for part in raw.split(";"):
            k, _, v = part.partition("=")
            tags[k] = _unescape(v)
    prefix = ""
    if rest.startswith(":"):
        prefix, _, rest = rest[1:].partition(" ")
    head, sep, trailing = rest.partition(" :")
    words = head.split()
    command, params = (words[0] if words else ""), words[1:]
    if sep:
        params.append(trailing)
    return tags, prefix, command, params


def _at(tags: dict[str, str]) -> str | None:
    ms = tags.get("tmi-sent-ts") or tags.get("time")
    if ms and ms.isdigit():
        return datetime.fromtimestamp(int(ms) / 1000).astimezone().isoformat(timespec="seconds")
    return None


def decode(text: str) -> list[dict] | None:
    """一段 IRC 文本 → 认出的说话 / 订阅 / 送礼；不是 IRC 交回 None。"""
    if not looks_like(text):
        return None
    out: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        tags, prefix, command, params = parse(line)
        who = tags.get("display-name") or prefix.split("!")[0] or None
        if command == "PRIVMSG" and len(params) >= 2:
            rec = {"kind": "弹幕", "method": command, "who": who, "text": params[-1]}
        elif command == "USERNOTICE":
            msg_id = tags.get("msg-id", "").lower()
            kind = next((zh for w, zh in _NOTICE_KINDS if w in msg_id), "")
            if not kind:
                continue
            said = tags.get("system-msg") or (params[-1] if len(params) >= 2 else "")
            rec = {"kind": kind, "method": f"{command}:{msg_id}", "who": who, "text": said}
        else:
            continue
        if at := _at(tags):
            rec["at"] = at
        out.append({k: v for k, v in rec.items() if v})
    return out
