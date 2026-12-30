"""旁听 WebSocket（RFC 6455）：字节照原样转发，这里只把流过的帧拆开记下消息；支持 permessage-deflate（RFC 7692）。"""

from __future__ import annotations

import time
import zlib

from cyber_worker.automation.netcap.model import WsMessage

KEEP = 64 * 1024        # 一条消息最多留这么长
TAIL = b"\x00\x00\xff\xff"


class FrameReader:
    """一个方向的帧：喂字节，吐出完整的消息（分片的拼起来）。解不开就不再记，转发不受影响。"""

    def __init__(self, from_client: bool, deflate: bool = False, no_context: bool = False):
        self.from_client = from_client
        self.deflate = deflate
        self.no_context = no_context  # 对方声明不保留压缩上下文：每条消息新开解压器
        self._inflate = zlib.decompressobj(-15)
        self._buf = bytearray()
        self._parts: list[bytes] = []
        self._opcode = 0
        self._compressed = False
        self.broken = False

    def feed(self, data: bytes) -> list[WsMessage]:
        if self.broken:
            return []
        self._buf += data
        out: list[WsMessage] = []
        try:
            while (m := self._frame()) is not None:
                if m is not True:
                    out.append(m)
        except (ValueError, zlib.error):
            self.broken = True
        return out

    def _frame(self):
        b = self._buf
        if len(b) < 2:
            return None
        fin, rsv1, opcode = b[0] & 0x80, b[0] & 0x40, b[0] & 0x0F
        masked, n = b[1] & 0x80, b[1] & 0x7F
        at = 2
        if n == 126:
            if len(b) < 4:
                return None
            n, at = int.from_bytes(b[2:4], "big"), 4
        elif n == 127:
            if len(b) < 10:
                return None
            n, at = int.from_bytes(b[2:10], "big"), 10
        mask = b""
        if masked:
            if len(b) < at + 4:
                return None
            mask, at = bytes(b[at:at + 4]), at + 4
        if len(b) < at + n:
            return None
        payload = bytes(b[at:at + n])
        del b[:at + n]
        if mask:
            payload = _unmask(payload, mask)
        if opcode >= 8:  # 控制帧（关闭、ping、pong）：不算消息
            return True
        if opcode:  # 新消息的第一帧
            self._opcode, self._compressed, self._parts = opcode, bool(rsv1) and self.deflate, []
        self._parts.append(payload)
        if not fin:
            return True
        data = b"".join(self._parts)
        self._parts = []
        if self._compressed:
            if self.no_context:
                self._inflate = zlib.decompressobj(-15)
            data = self._inflate.decompress(data + TAIL)
        return WsMessage(time.time(), self.from_client, self._opcode, len(data), data[:KEEP])


def _unmask(payload: bytes, mask: bytes) -> bytes:
    n = len(payload)
    key = int.from_bytes((mask * (n // 4 + 1))[:n], "big")
    return (int.from_bytes(payload, "big") ^ key).to_bytes(n, "big")


def deflate_of(extensions: str) -> tuple[bool, bool, bool]:
    """握手回的 Sec-WebSocket-Extensions → (用不用压缩, 网页那边不留上下文, 服务器那边不留上下文)。"""
    low = extensions.lower()
    if "permessage-deflate" not in low:
        return False, False, False
    return True, "client_no_context_takeover" in low, "server_no_context_takeover" in low
