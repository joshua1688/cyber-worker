"""「键@=值/」文本序列化（斗鱼弹幕用的 STT 格式）→ 一条条 {键: 值}。

帧：每个包前面 12 字节小端包头：长度（写两遍，一样）、2 字节消息类型、2 字节保留，正文以 \\0 结尾。
正文：「type@=chatmsg/nn@=名字/txt@=内容/」，值里的「/」写成「@S」、「@」写成「@A」。
值本身可能又是一段转义过的同样格式（列表），这里只解一层，够认谁说了什么。"""

from __future__ import annotations

import re
import struct

HEAD = 12
PACKETS_MAX = 2000
_PAIR = re.compile(r"^[A-Za-z_][\w-]*@=")


def split(data: bytes) -> list[bytes] | None:
    """一帧 → 每个包的正文；长度没写两遍、对不上整帧就 None。"""
    out: list[bytes] = []
    at = 0
    while at < len(data):
        if len(data) - at < HEAD or len(out) >= PACKETS_MAX:
            return None
        first, second = struct.unpack_from("<II", data, at)
        if first != second or first < HEAD - 4 or at + 4 + first > len(data):
            return None
        out.append(data[at + HEAD:at + 4 + first].rstrip(b"\x00"))
        at += 4 + first
    return out or None


def _unescape(v: str) -> str:
    return v.replace("@S", "/").replace("@A", "@")


def parse(text: str) -> dict[str, str] | None:
    """一段正文 → {键: 值}；不是「键@=值/」的样子就 None。"""
    parts = [p for p in text.split("/") if p]
    if not parts or not all(_PAIR.match(p) for p in parts):
        return None
    return {k: _unescape(v) for k, _, v in (p.partition("@=") for p in parts)}


def messages(data: bytes) -> list[dict[str, str]] | None:
    bodies = split(data)
    if bodies is None:
        return None
    out = [m for b in bodies if (m := parse(b.decode("utf-8", "replace"))) is not None]
    return out if out or not bodies else None
