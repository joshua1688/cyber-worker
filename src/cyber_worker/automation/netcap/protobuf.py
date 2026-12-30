"""不知道格式定义也能拆开 protobuf（schema-less decoding）：按线上编码（wire format）读出字段号和值。

拆出来是普通的 dict：键是字段号（"1"、"2"…），重复出现的字段是 list。长度前缀的值（wire type 2）有三种可能，按顺序试：
像人写的文字 → str；能完整拆成一个子消息 → dict；gzip 压缩的 → 解开再试；都不是 → 丢掉（图片、加密数据之类）。
gRPC / gRPC-Web 的帧（1 字节标记 + 4 字节长度）先剥掉。"""

from __future__ import annotations

import zlib

DEPTH = 12          # 子消息最多往里拆几层
FIELD_MAX = 1 << 29  # 合法字段号的上限
PRINTABLE = 0.9     # 这么多字符是可见字符，才当文字
FIELDS_MAX = 2000   # 一个消息最多这么多字段（防止乱码拆出一大堆）


class NotProtobuf(ValueError):
    pass


def _varint(b: bytes, at: int) -> tuple[int, int]:
    n = shift = 0
    while True:
        if at >= len(b) or shift > 63:
            raise NotProtobuf("varint 没读完")
        c = b[at]
        at += 1
        n |= (c & 0x7F) << shift
        if not c & 0x80:
            return n, at
        shift += 7


def _text(raw: bytes) -> str | None:
    if not raw:
        return ""
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    shown = sum(1 for c in s if c.isprintable() or c in "\n\r\t")
    return s if shown >= PRINTABLE * len(s) else None


def _gunzip(raw: bytes) -> bytes | None:
    if raw[:2] != b"\x1f\x8b":
        return None
    try:
        return zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw)
    except zlib.error:
        return None


def _value(raw: bytes, depth: int) -> object | None:
    """长度前缀的值：文字、子消息、压缩的子消息，或认不出（None）。
    开头是可见字符、中间也没有控制字符的直接当文字；字段号 1–3 的字段头都小于 0x20（换行 0x0A 就是 1 号字段），
    所以开头是控制字符的先试着拆成子消息。"""
    s = _text(raw)
    if s is not None and raw[:1] >= b" " and not any(c < " " and c not in "\n\r\t" for c in s):
        return s
    if depth < DEPTH:
        try:
            return decode(raw, depth + 1)
        except NotProtobuf:
            pass
        if (unzipped := _gunzip(raw)) is not None:
            try:
                return decode(unzipped, depth + 1)
            except NotProtobuf:
                return _text(unzipped)
    return s


def decode(data: bytes, depth: int = 0) -> dict:
    """拆一个 protobuf 消息；不像 protobuf 就抛 NotProtobuf。"""
    out: dict[str, object] = {}
    at, count = 0, 0
    while at < len(data):
        key, at = _varint(data, at)
        field, wire = key >> 3, key & 7
        value: object
        if not 0 < field < FIELD_MAX:
            raise NotProtobuf("字段号不对")
        if wire == 0:
            value, at = _varint(data, at)
        elif wire == 1:
            if at + 8 > len(data):
                raise NotProtobuf("64 位值没读完")
            value, at = int.from_bytes(data[at:at + 8], "little"), at + 8
        elif wire == 5:
            if at + 4 > len(data):
                raise NotProtobuf("32 位值没读完")
            value, at = int.from_bytes(data[at:at + 4], "little"), at + 4
        elif wire == 2:
            n, at = _varint(data, at)
            if at + n > len(data):
                raise NotProtobuf("长度超出")
            value, at = _value(bytes(data[at:at + n]), depth), at + n
        else:  # 3 / 4 是早就不用的 group，6 / 7 不存在
            raise NotProtobuf("wire type 不对")
        count += 1
        if count > FIELDS_MAX:
            raise NotProtobuf("字段太多")
        if value is None:
            continue
        k = str(field)
        if k in out:
            prev = out[k]
            if isinstance(prev, list):
                prev.append(value)
            else:
                out[k] = [prev, value]
        else:
            out[k] = value
    if not out and data:
        raise NotProtobuf("什么也没拆出来")
    return out


def grpc_frames(data: bytes) -> list[bytes] | None:
    """gRPC / gRPC-Web 的长度前缀帧（标记 0 = 数据，1 = 压缩的数据，0x80 = 尾部信息）；不是这种格式是 None。"""
    frames: list[bytes] = []
    at = 0
    while at < len(data):
        if at + 5 > len(data):
            return None
        flag, n = data[at], int.from_bytes(data[at + 1:at + 5], "big")
        if flag not in (0, 1, 0x80, 0x81) or at + 5 + n > len(data):
            return None
        body = data[at + 5:at + 5 + n]
        if flag & 0x80 == 0:
            frames.append(_gunzip(body) or body if flag & 1 else body)
        at += 5 + n
    return frames if frames else None


def parse(data: bytes) -> list[dict]:
    """一段二进制里的 protobuf 消息（gRPC 帧拆开、整段 gzip 先解开）；拆不出来是空的。"""
    if not data or len(data) < 2:
        return []
    raw = _gunzip(data) or data
    for chunks in (grpc_frames(raw), [raw]):
        if not chunks:
            continue
        out: list[dict] = []
        for c in chunks:
            try:
                out.append(decode(c))
            except NotProtobuf:
                out = []
                break
        if out:
            return out
    return []
