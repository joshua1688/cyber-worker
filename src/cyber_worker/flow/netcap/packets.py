"""带包头的二进制帧拆成一个个包的正文（直播弹幕常见的写法）。

很多直播的推送帧是「包头 + 正文」一个接一个：包头开头 4 字节（大端）是这个包的总长、接着 2 字节是包头长，
正文可能再压缩（zlib / gzip / brotli），解开后里面又是同样的一串包。这里不认哪家，只按这个形状拆：
整帧必须正好被这些包拆完，否则就不是这种帧（交回空，让上层照原来的办法认）。"""

from __future__ import annotations

import struct
import zlib

try:
    import brotli  # type: ignore[import-not-found,unused-ignore]
except ImportError:  # pragma: no cover
    brotli = None

HEAD_MIN, HEAD_MAX = 8, 64   # 包头长在这之间才像
DEPTH = 3                    # 压缩里套包、包里再压缩，最多拆这么多层
PACKETS_MAX = 2000


def _inflate(body: bytes) -> bytes | None:
    """正文是压缩的就解开；不是交回 None。brotli 没有魔数，只在别的都不像时试，解不开就算不是。"""
    if body[:2] == b"\x1f\x8b" or body[:1] == b"\x78":
        try:
            return zlib.decompressobj(16 + zlib.MAX_WBITS if body[:2] == b"\x1f\x8b" else zlib.MAX_WBITS).decompress(body)
        except zlib.error:
            return None
    if brotli is not None and body[:1] not in (b"{", b"["):
        try:
            return brotli.decompress(body)
        except brotli.error:
            return None
    return None


def split(data: bytes, depth: int = DEPTH) -> list[bytes] | None:
    """一帧 → 每个包的正文（已解压、已拆到底）；整帧不是这种包就 None。"""
    bodies: list[bytes] = []
    at = 0
    while at < len(data):
        if len(data) - at < HEAD_MIN or len(bodies) >= PACKETS_MAX:
            return None
        total, head = struct.unpack_from(">IH", data, at)
        if not HEAD_MIN <= head <= HEAD_MAX or total < head or at + total > len(data):
            return None
        bodies.append(data[at + head:at + total])
        at += total
    if not bodies:
        return None
    out: list[bytes] = []
    for body in bodies:
        inner = _inflate(body) if depth > 0 and body else None
        nested = split(inner, depth - 1) if inner else None
        if nested is not None:
            out += nested
        elif inner is not None:
            out.append(inner)
        else:
            out.append(body)
    return out
