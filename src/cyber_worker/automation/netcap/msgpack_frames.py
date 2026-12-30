"""没有说明书的 MessagePack 数据 → 普通的字典 / 列表（字段名照原样，常常是数字编号）。

推送和接口里常见「包头 + MessagePack」：包头多长、里面写什么各家不同。这里不认哪家，只按形状认：
从开头往后最多跳 HEAD_MAX 字节，哪一处起能把剩下的整段正好解成一个或几个结构（字典，或装着字典的列表），
就是这种数据；正文是 zlib / gzip 压缩的先解开再认。认法很严，免得把别的二进制（protobuf）误当成它：
- 整段必须正好解完，一个字节不多不少；
- 每一个顶层值都要是结构，不能是单个数字；
- 文字必须是正经的 UTF-8；
- 至少有一个像样的字段名或文字。
值里的二进制块再按同样办法试一次，文字里装着的 JSON 也解开换进来。"""

from __future__ import annotations

import zlib
from typing import Any

import msgpack

from cyber_worker.automation.netcap import records

HEAD_MAX = 16          # 前面的包头最多这么长
DEPTH = 4              # 二进制块里再套 MessagePack，最多拆这么多层
OBJECTS_MAX = 2000     # 一段里最多这么多个顶层结构
_Z = (b"\x78\x01", b"\x78\x5e", b"\x78\x9c", b"\x78\xda", b"\x1f\x8b")


def _inflate(body: bytes) -> bytes | None:
    if body[:2] not in _Z:
        return None
    try:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS if body[:2] == b"\x1f\x8b" else zlib.MAX_WBITS)
        out = d.decompress(body)
    except zlib.error:
        return None
    return out if d.eof and not d.unused_data else None


def _whole(body: bytes) -> list[Any] | None:
    """整段正好解成几个结构；不是就 None。"""
    if not body or body[0] < 0x80:   # 0x00–0x7f 是单个小整数，不是结构
        return None
    u = msgpack.Unpacker(raw=False, strict_map_key=False, timestamp=1, unicode_errors="strict",
                         max_buffer_size=len(body) + 1)
    u.feed(body)
    out: list[Any] = []
    try:
        for obj in u:
            if not isinstance(obj, dict | list) or len(out) >= OBJECTS_MAX:
                return None
            out.append(obj)
    except (ValueError, TypeError, OverflowError, msgpack.ExtraData, msgpack.FormatError, msgpack.StackError):
        return None
    if not out or u.tell() != len(body):
        return None
    return out


def _structured(objs: list[Any]) -> bool:
    """像数据：有字典，至少一个两个字以上的文字字段名或文字值。"""
    def walk(v: Any, depth: int = 0) -> tuple[bool, bool]:
        if depth > 6:
            return False, False
        if isinstance(v, dict):
            has_text = any(isinstance(k, str) and len(k) >= 2 for k in v)
            for x in v.values():
                _, t = walk(x, depth + 1)
                has_text = has_text or t
            return True, has_text
        if isinstance(v, list):
            found = [walk(x, depth + 1) for x in v[:50]]
            return any(d for d, _ in found), any(t for _, t in found)
        return False, isinstance(v, str) and len(v) >= 2
    dicts, text = False, False
    for o in objs:
        d, t = walk(o)
        dicts, text = dicts or d, text or t
    return dicts and text


def _clean(v: Any, depth: int) -> Any:
    """二进制块：能再解就解，是文字就成文字，都不是就丢掉；文字里的 JSON 换成结构；扩展类型丢掉；字段名一律成文字。"""
    if isinstance(v, dict):
        return {str(k): _clean(x, depth) for k, x in v.items()}   # 字段名一律成文字，和 JSON 一样
    if isinstance(v, list):
        return [_clean(x, depth) for x in v]
    if isinstance(v, bytes):
        inner = parse(v, depth + 1) if depth < DEPTH else None
        if inner:
            return inner[0] if len(inner) == 1 else inner
        try:
            return v.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(v, str) and v[:1] in ("{", "[") and (obj := records.parse_json(v.encode())) is not None:
        return obj
    if isinstance(v, msgpack.ExtType):
        return None
    return v


def parse(data: bytes, depth: int = 0) -> list[Any] | None:
    """一段二进制里的 MessagePack 结构（已跳过包头、已解压）；不是这种数据就 None。"""
    if len(data) < 2:
        return None
    for at in range(min(HEAD_MAX, len(data) - 1) + 1):
        body = data[at:]
        objs = _whole(body)
        if objs is None and (inner := _inflate(body)) is not None:
            objs = _whole(inner)
        if objs is not None and _structured(objs):
            return [_clean(o, depth) for o in objs]
    return None
