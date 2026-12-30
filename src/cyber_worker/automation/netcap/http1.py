"""HTTP/1.1 报文：读请求行 / 状态行和头，按 Content-Length / 分块（chunked）/ 读到断开 原样转发正文，同时复制一份（tee）。

代理是字节透明的：读到什么就原样写给另一边（除了去掉解不开的压缩方式），解析只是为了知道一个报文到哪结束、顺手记下来。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from cyber_worker.automation.netcap.model import Headers, header

HEAD_MAX = 256 * 1024   # 请求行 / 状态行 + 头最长这么多
CHUNK = 64 * 1024


class BadMessage(Exception):
    pass


@dataclass
class Head:
    first: str          # 请求行或状态行
    headers: Headers
    raw: bytes          # 原样的字节（含结尾空行）

    @property
    def parts(self) -> list[str]:
        return self.first.split(" ", 2)


METHODS = frozenset({"GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS", "PATCH", "CONNECT", "TRACE"})


async def sniff_method(reader: asyncio.StreamReader, wait: float, got: bytes = b"") -> tuple[bytes, bool]:
    """连接上先来的几个字节：(读到的, 是不是 HTTP 请求)。HTTP 一开口就是「方法 + 空格」；
    wait 秒里一个字节都没来（对方等服务器先开口的协议）或开头不是方法，就不是。got：已经先读走的第一个字节。"""
    if got and not got.isalpha():
        return got, False
    try:
        while len(got) <= max(map(len, METHODS)):
            b = await asyncio.wait_for(reader.read(1), wait if not got else wait * 4)
            if not b:
                return got, False
            got += b
            if b == b" ":
                return got, got[:-1].decode("latin-1") in METHODS
            if not (b"A" <= b <= b"Z"):
                return got, False
    except TimeoutError:
        return got, False
    return got, False


async def read_head(reader: asyncio.StreamReader, prefix: bytes = b"") -> Head | None:
    """读到空行为止；对方关了（没有新的报文）是 None。prefix：已经先读走的开头几个字节。"""
    try:
        raw = prefix + await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError as e:
        if not e.partial.strip():
            return None
        raise BadMessage("报文没读完就断了") from e
    except asyncio.LimitOverrunError as e:
        raise BadMessage("头太长") from e
    lines = raw.decode("latin-1").split("\r\n")
    first = lines[0]
    headers: Headers = []
    for line in lines[1:]:
        if not line:
            continue
        if ":" not in line:
            raise BadMessage(f"头不对：{line[:40]}")
        k, v = line.split(":", 1)
        headers.append((k.strip(), v.strip()))
    return Head(first, headers, raw)


def build_head(first: str, headers: Headers) -> bytes:
    return (first + "\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers) + "\r\n").encode("latin-1")


class Tee:
    """转发时复制下来的正文：最多 `cap` 字节（0 = 不留），总长照算。"""

    def __init__(self, cap: int):
        self.cap = cap
        self.buf = bytearray()
        self.size = 0
        self.truncated = False

    def add(self, data: bytes) -> None:
        self.size += len(data)
        room = self.cap - len(self.buf)
        if room > 0:
            self.buf += data[:room]
        if len(data) > max(room, 0):
            self.truncated = self.cap > 0

    @property
    def data(self) -> bytes:
        return bytes(self.buf)


def is_chunked(headers: Headers) -> bool:
    return "chunked" in header(headers, "transfer-encoding").lower()


def length_of(headers: Headers) -> int | None:
    v = header(headers, "content-length")
    try:
        return int(v.split(",")[0]) if v else None
    except ValueError as e:
        raise BadMessage("Content-Length 不对") from e


async def relay_body(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, headers: Headers, tee: Tee,
                     until_close: bool = False) -> None:
    """把一个报文的正文原样从 reader 转到 writer，内容（分块的去掉分块框架）复制进 tee。"""
    if is_chunked(headers):
        while True:
            line = await reader.readuntil(b"\r\n")
            writer.write(line)
            try:
                n = int(line.split(b";", 1)[0].strip() or b"0", 16)
            except ValueError as e:
                raise BadMessage("分块长度不对") from e
            if n == 0:  # 结尾：可能还有 trailer 头，到空行为止
                while True:
                    t = await reader.readuntil(b"\r\n")
                    writer.write(t)
                    if t == b"\r\n":
                        break
                break
            left = n
            while left:
                data = await reader.read(min(left, CHUNK))
                if not data:
                    raise BadMessage("分块没读完就断了")
                writer.write(data)
                tee.add(data)
                left -= len(data)
                await writer.drain()
            writer.write(await reader.readexactly(2))
        await writer.drain()
        return
    size = length_of(headers)
    if size is not None:
        left = size
        while left:
            data = await reader.read(min(left, CHUNK))
            if not data:
                raise BadMessage("正文没读完就断了")
            writer.write(data)
            tee.add(data)
            left -= len(data)
            await writer.drain()
        return
    if until_close:  # 响应没写长度、也不分块：读到服务器断开为止
        while data := await reader.read(CHUNK):
            writer.write(data)
            tee.add(data)
            await writer.drain()


def wants_close(version: str, headers: Headers) -> bool:
    conn = header(headers, "connection").lower()
    if "close" in conn:
        return True
    return version.upper() == "HTTP/1.0" and "keep-alive" not in conn
