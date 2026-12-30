"""快手系长连接（KLink）帧：解密，交出里面的推送正文（AcFun、快手直播的弹幕走这条）。

帧：2 字节魔数 AB CD、2 字节版本、4 字节包头长、4 字节正文长（大端），然后 protobuf 包头、正文。
包头 2 号字段是用户编号，8 号字段是用哪把钥匙：1 = 登录时接口回复里给的钥匙（同一层 userId 旁边的 xxxSecurity），
2 = 握手回复（Basic.Register）里给的会话钥匙。正文 = 16 字节初始向量 + AES-128-CBC（PKCS#7 补齐）。
解开是 protobuf：1 号字段命令名，4 号字段内容；推送（Push.…）的内容里 1 号是消息类型、2 号压缩方式（2 = gzip）、
3 号是消息本身。钥匙从抓到的接口回复里学（learn），不写死；没学到钥匙的帧认不了，跳过。"""

from __future__ import annotations

import base64
import gzip
import struct

MAGIC = b"\xab\xcd"
HEAD = 12
KEY_SERVICE, KEY_SESSION = 1, 2
REGISTER = "Basic.Register"
PUSH = "Push."
GZIP = 2


def _varint(b: bytes, i: int) -> tuple[int, int]:
    v = s = 0
    while True:
        if i >= len(b):
            raise ValueError("varint 没结束")
        c = b[i]
        i += 1
        v |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return v, i


def fields(b: bytes) -> dict[int, int | bytes]:
    """一层 protobuf 的字段（字节原样留着：钥匙、正文都是字节）；同号字段留第一个。"""
    out: dict[int, int | bytes] = {}
    i = 0
    while i < len(b):
        tag, i = _varint(b, i)
        f, wire = tag >> 3, tag & 7
        v: int | bytes
        if wire == 0:
            v, i = _varint(b, i)
        elif wire == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif wire == 1:
            v, i = b[i:i + 8], i + 8
        elif wire == 5:
            v, i = b[i:i + 4], i + 4
        else:
            raise ValueError("不认识的字段类型")
        out.setdefault(f, v)
    return out


def _decrypt(raw: bytes, key: bytes) -> bytes | None:
    from Crypto.Cipher import AES

    if len(raw) < 32 or (len(raw) - 16) % 16:
        return None
    out = AES.new(key, AES.MODE_CBC, raw[:16]).decrypt(raw[16:])
    pad = out[-1]
    return out[:-pad] if 0 < pad <= 16 and out[-pad:] == bytes([pad]) * pad else None


def _key_of(v: object) -> bytes | None:
    if not isinstance(v, str):
        return None
    try:
        raw = base64.b64decode(v, validate=True)
    except ValueError:
        return None
    return raw if len(raw) in (16, 24, 32) else None


class KLink:
    def __init__(self) -> None:
        self.keys: dict[int, bytes] = {}                     # 用户编号 → 登录给的钥匙
        self.sessions: dict[tuple[str, int], bytes] = {}     # (连接, 用户编号) → 会话钥匙

    def learn(self, obj: object, depth: int = 0) -> None:
        """接口回复（JSON）里同一层有 userId 和 xxxSecurity：记下这个用户的钥匙。"""
        if depth > 6:
            return
        if isinstance(obj, dict):
            uid = next((v for k, v in obj.items() if k.lower() in ("userid", "user_id") and isinstance(v, int)), None)
            key = next((_key_of(v) for k, v in obj.items() if k.lower().endswith("security") and _key_of(v)), None)
            if uid is not None and key is not None:
                self.keys[uid] = key
            for v in obj.values():
                self.learn(v, depth + 1)
        elif isinstance(obj, list):
            for x in obj:
                self.learn(x, depth + 1)

    def open(self, conn: str, data: bytes) -> list[bytes] | None:
        """不是这种帧：None；是：解开的推送消息（可能为空：心跳、没有钥匙的）。"""
        if len(data) < HEAD or not data.startswith(MAGIC):
            return None
        head_len, body_len = struct.unpack_from(">II", data, 4)
        if HEAD + head_len + body_len != len(data):
            return None
        try:
            head = fields(data[HEAD:HEAD + head_len])
        except ValueError:
            return None
        uid, which = head.get(2), head.get(8, 0)
        if not isinstance(uid, int):
            return []
        key = self.keys.get(uid) if which == KEY_SERVICE else self.sessions.get((conn, uid)) if which == KEY_SESSION else None
        body = data[HEAD + head_len:]
        plain = body if which == 0 else _decrypt(body, key) if key else None
        if plain is None:
            return []
        try:
            top = fields(plain)
        except ValueError:
            return []
        cmd = top.get(1)
        content = top.get(4)
        if not isinstance(cmd, bytes) or not isinstance(content, bytes):
            return []
        name = cmd.decode("utf-8", "replace")
        try:
            inner = fields(content)
        except ValueError:
            return []
        sess = inner.get(2)
        if name == REGISTER and isinstance(sess, bytes) and len(sess) in (16, 24, 32):
            self.sessions[(conn, uid)] = sess
            return []
        if not name.startswith(PUSH):
            return []
        msg = inner.get(3)
        if not isinstance(msg, bytes) or not msg:
            return []
        if inner.get(2) == GZIP or msg[:2] == b"\x1f\x8b":
            try:
                msg = gzip.decompress(msg)
            except OSError:
                return []
        return [msg]
