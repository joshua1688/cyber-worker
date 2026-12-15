"""一直不结束的响应（流式返回）：边转发边拆成一条条消息，不等整个响应结束。

两种通用格式：
- Server-Sent Events（text/event-stream，WHATWG HTML 标准）：空行隔开一个事件，`data:` 行拼起来是内容。
- 每行一个 JSON（application/x-ndjson、application/jsonl、application/stream+json，JSON Lines）。
响应带 gzip / deflate 压缩的，先流式解压。"""

from __future__ import annotations

import zlib

STREAM_MIMES = {"text/event-stream": "sse", "application/x-ndjson": "lines", "application/ndjson": "lines",
                "application/jsonl": "lines", "application/x-jsonlines": "lines", "application/stream+json": "lines",
                "application/json-seq": "lines"}
EVENT_MAX = 1024 * 1024   # 一个事件最多这么长；超过还没结束就丢掉这段（坏的流不撑爆内存）


def mode_of(mime: str) -> str:
    """这个类型是不是流式返回：'sse' / 'lines'，不是是 ''。"""
    return STREAM_MIMES.get(mime.lower().strip(), "")


class EventSplitter:
    """喂响应正文（已去掉分块框架、可能还压缩着），吐出一条条消息的内容。"""

    def __init__(self, mode: str, encoding: str = ""):
        self.mode = mode
        enc = encoding.strip().lower()
        self._inflate = (zlib.decompressobj(16 + zlib.MAX_WBITS) if enc in ("gzip", "x-gzip")
                         else zlib.decompressobj() if enc == "deflate" else None)
        self.broken = enc not in ("", "identity", "gzip", "x-gzip", "deflate")  # 解不开的压缩：不拆，照样转发
        self._buf = b""
        self._data: list[bytes] = []

    def feed(self, chunk: bytes) -> list[bytes]:
        if self.broken:
            return []
        if self._inflate is not None:
            try:
                chunk = self._inflate.decompress(chunk)
            except zlib.error:
                self.broken = True
                return []
        return self._split(chunk)

    def _split(self, chunk: bytes) -> list[bytes]:
        self._buf += chunk
        out: list[bytes] = []
        while (cut := self._buf.find(b"\n")) >= 0:
            line, self._buf = self._buf[:cut].rstrip(b"\r"), self._buf[cut + 1:]
            if self.mode == "lines":
                line = line.strip().lstrip(b"\x1e")  # json-seq 每条前有一个 RS 字符
                if line:
                    out.append(line)
            elif not line:  # 空行：一个事件结束
                if self._data:
                    out.append(b"\n".join(self._data))
                self._data = []
            elif line.startswith(b"data:"):
                v = line[5:]
                self._data.append(v[1:] if v.startswith(b" ") else v)
        if len(self._buf) > EVENT_MAX or sum(map(len, self._data)) > EVENT_MAX:
            self._buf, self._data = b"", []
        return out

    def close(self) -> list[bytes]:
        """流结束：最后一个没写空行的事件也算。"""
        if self.broken:
            return []
        return self._split(b"\n\n" if self.mode == "sse" else b"\n")
