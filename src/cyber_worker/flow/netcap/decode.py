"""按 Content-Encoding 解压正文。只留了前面一段（超过上限）也尽量解出前面的部分。"""

from __future__ import annotations

import zlib

try:  # 有就能解 br；没有的话代理会把请求里的 br 去掉（见 proxy.ACCEPTED）
    import brotli  # type: ignore[import-not-found,unused-ignore]
except ImportError:  # pragma: no cover - 看装没装
    brotli = None

DECODABLE = {"gzip", "x-gzip", "deflate", "identity", ""} | ({"br"} if brotli else set())


def decode(body: bytes, encoding: str) -> bytes | None:
    """解压后的正文；不认识的压缩方式或坏了是 None。"""
    out = body
    for enc in [e.strip().lower() for e in encoding.split(",") if e.strip()][::-1]:  # 后加的先解
        if enc in ("identity", ""):
            continue
        try:
            if enc in ("gzip", "x-gzip"):
                out = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(out)
            elif enc == "deflate":
                try:
                    out = zlib.decompressobj().decompress(out)
                except zlib.error:  # 有的服务器给的是不带头的 deflate
                    out = zlib.decompressobj(-zlib.MAX_WBITS).decompress(out)
            elif enc == "br" and brotli is not None:
                out = brotli.decompress(out)
            else:
                return None
        except Exception:  # noqa: BLE001 - 各种解压库的错误不一样
            return None
    return out
