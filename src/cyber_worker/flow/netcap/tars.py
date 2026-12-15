"""TARS（JCE）二进制编码不靠定义解开 → {字段号: 值}，和 protobuf.decode 一个样子。

TARS 是腾讯公开的序列化格式：每个值前面一个头，高 4 位是字段号（15 表示下一字节才是字段号），低 4 位是类型：
0/1/2/3 整数（1/2/4/8 字节，大端）、4 float、5 double、6/7 字符串（1/4 字节长度）、8 map、9 list、
10/11 结构开始/结束、12 零、13 字节串（SIMPLE_LIST：一个类型字节 + 长度 + 字节）。
字节串里常常又是一段 TARS（推送消息套消息），能整段解开、里面有字的就换成解开的样子。"""

from __future__ import annotations

import struct

DEPTH = 12
ITEMS_MAX = 5000


class TarsError(ValueError):
    pass


class _Reader:
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.at + n > len(self.data):
            raise TarsError("读过头了")
        out = self.data[self.at:self.at + n]
        self.at += n
        return out

    def head(self) -> tuple[int, int]:
        b = self.take(1)[0]
        tag, kind = b >> 4, b & 0x0F
        if tag == 15:
            tag = self.take(1)[0]
        return tag, kind

    def number(self) -> int:
        _tag, kind = self.head()
        v = self.value(kind, 0)
        if not isinstance(v, int):
            raise TarsError("这里该是长度")
        return v

    def value(self, kind: int, depth: int) -> object:
        if depth > DEPTH:
            raise TarsError("套得太深")
        if kind in (0, 1, 2, 3):
            size = (1, 2, 4, 8)[kind]
            return int.from_bytes(self.take(size), "big", signed=True)
        if kind == 4:
            return struct.unpack(">f", self.take(4))[0]
        if kind == 5:
            return struct.unpack(">d", self.take(8))[0]
        if kind in (6, 7):
            n = self.take(1)[0] if kind == 6 else int.from_bytes(self.take(4), "big")
            return _text(self.take(n), depth)
        if kind == 8:
            n = self.number()
            if not 0 <= n <= ITEMS_MAX:
                raise TarsError("map 太大")
            out: dict = {}
            for _ in range(n):
                k = self.value(self.head()[1], depth + 1)
                out[k if isinstance(k, (str, int)) else str(k)] = self.value(self.head()[1], depth + 1)
            return out
        if kind == 9:
            n = self.number()
            if not 0 <= n <= ITEMS_MAX:
                raise TarsError("list 太大")
            return [self.value(self.head()[1], depth + 1) for _ in range(n)]
        if kind == 10:
            return self.struct(depth + 1)
        if kind == 12:
            return 0
        if kind == 13:
            self.take(1)                     # 元素类型（总是 0：字节）
            n = self.number()
            return _inner(self.take(n), depth)
        raise TarsError(f"不认识的类型 {kind}")

    def struct(self, depth: int, until_end: bool = True) -> dict:
        out: dict = {}
        while self.at < len(self.data):
            tag, kind = self.head()
            if kind == 11:
                return out
            v = self.value(kind, depth)
            if tag in out:                   # 同一字段号出现两次：不是正常的结构
                raise TarsError("字段号重复")
            out[tag] = v
        if until_end:
            return out
        raise TarsError("结构没结束")


def _text(raw: bytes, depth: int) -> object:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return _inner(raw, depth)


def _inner(raw: bytes, depth: int) -> object:
    """字节串：整段是一个 TARS 结构就解开，否则原样。"""
    if raw and depth < DEPTH:
        try:
            r = _Reader(raw)
            tree = r.struct(depth + 1)
            if r.at == len(raw) and tree:
                return tree
        except TarsError:
            pass
    return raw


def decode(data: bytes) -> dict:
    """整段解成一个结构；解不开或没读完抛 TarsError。"""
    r = _Reader(data)
    tree = r.struct(0)
    if r.at != len(data) or not tree:
        raise TarsError("不是一段完整的 TARS")
    return tree
