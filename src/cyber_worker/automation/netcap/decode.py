"""按 Content-Encoding 解压正文。只留了前面一段（超过上限）也尽量解出前面的部分；流式返回边收边解。"""

from __future__ import annotations

import zlib
from typing import Any

try:  # 有就能解 br；没有的话代理会把请求里的 br 去掉（见 proxy._accepted）
    import brotli  # type: ignore[import-not-found,unused-ignore]
except ImportError:  # pragma: no cover - 看装没装
    brotli = None

DECODABLE = {"gzip", "x-gzip", "deflate", "identity", ""} | ({"br"} if brotli else set())


class DecodeError(ValueError):
    """不认识的压缩方式，或压缩的内容坏了。"""


class Decompressor:
    """一种压缩方式的流式解压：喂一段，吐出目前能解出来的。"""

    def __init__(self, encoding: str):
        self.encoding = encoding.strip().lower()
        if self.encoding not in DECODABLE:
            raise DecodeError(f"不认识的压缩方式：{encoding}")
        self._started = False
        self._codec: Any = (zlib.decompressobj(16 + zlib.MAX_WBITS) if self.encoding in ("gzip", "x-gzip")
                       else zlib.decompressobj() if self.encoding == "deflate"
                       else brotli.Decompressor() if self.encoding == "br" else None)

    def feed(self, data: bytes) -> bytes:
        if self._codec is None or not data:
            return data
        try:
            if self.encoding == "br":
                return self._codec.process(data)
            try:
                return self._codec.decompress(data)
            except zlib.error:
                if self.encoding != "deflate" or self._started:
                    raise
                self._codec = zlib.decompressobj(-zlib.MAX_WBITS)  # 有的服务器给的是不带头的 deflate
                return self._codec.decompress(data)
        except Exception as e:
            raise DecodeError(str(e)) from e
        finally:
            self._started = True


def decode(body: bytes, encoding: str) -> bytes | None:
    """解压后的正文；不认识的压缩方式或坏了是 None。"""
    out = body
    try:
        for enc in [e for e in encoding.split(",") if e.strip()][::-1]:  # 后加的先解
            out = Decompressor(enc).feed(out)
    except DecodeError:
        return None
    return out
