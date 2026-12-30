"""直播推送帧（抖音 / 快手这类弹幕）→ 谁说了什么。用自己拼的 protobuf 帧测，不放真实抓包内容。"""

import json
import time

from cyber_worker.automation.netcap import webcast
from cyber_worker.automation.netcap.model import WsMessage
from cyber_worker.automation.netcap.stream_items import StreamItems


def _varint(n: int) -> bytes:
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | 0x80]) if n else bytes([b])
        if not n:
            return out


def _f(num: int, wire: int, body: bytes) -> bytes:
    return _varint(num << 3 | wire) + body


def _str(num: int, s: str) -> bytes:
    raw = s.encode()
    return _f(num, 2, _varint(len(raw)) + raw)


def _sub(num: int, body: bytes) -> bytes:
    return _f(num, 2, _varint(len(body)) + body)


def _int(num: int, n: int) -> bytes:
    return _f(num, 0, _varint(n))


def _user(uid: int, nick: str) -> bytes:
    return _int(1, uid) + _str(3, nick) + _str(5, "http://p.test/avatar.jpg")


def _chat(nick: str, text: str, at: int) -> bytes:
    payload = _sub(2, _user(254737230874039, nick)) + _str(3, text) + _int(15, at)
    return _str(1, "WebcastChatMessage") + _sub(2, payload)


def _member(nick: str) -> bytes:
    payload = _sub(2, _user(1734688815153, nick)) + _str(3, "来了")  # 进场文案不是弹幕正文
    return _str(1, "WebcastMemberMessage") + _sub(2, payload)


def _frame(*messages: bytes) -> bytes:
    response = b"".join(_sub(1, m) for m in messages)
    return _str(7, "msg") + _sub(8, response)


def test_decodes_danmaku_as_who_and_text():
    now = int(time.time())
    data = _frame(_chat("迎财纳运", "怎么了", now), _member("黄大妈"), _chat("小明", "666", now))
    got = webcast.decode(data)
    chats = [r for r in got if r["kind"] == "弹幕"]
    assert [(r["who"], r["text"]) for r in chats] == [("迎财纳运", "怎么了"), ("小明", "666")]
    assert chats[0]["at"].startswith("20")
    member = [r for r in got if r["kind"] == "进场"]
    assert member and member[0]["who"] == "黄大妈" and "text" not in member[0]  # 进场没有弹幕正文


def test_badge_and_color_and_method_are_not_the_nickname():
    now = int(time.time())
    # 用户结构里混进勋章名、颜色码：昵称仍取真名
    user = (_int(1, 999999999) + _str(5, "http://p.test/a.jpg") + _str(3, "阿强")
            + _str(9, "荣誉等级22级勋章") + _str(11, "#8CE7FF"))
    chat = _str(1, "WebcastChatMessage") + _sub(2, _sub(2, user) + _str(3, "哈喽") + _int(15, now))
    data = _str(7, "msg") + _sub(8, _sub(1, chat))
    got = webcast.decode(data)
    assert got == [{"kind": "弹幕", "method": "WebcastChatMessage", "who": "阿强", "text": "哈喽",
                    "at": got[0]["at"]}]


def test_non_webcast_frames_return_none():
    assert webcast.decode(b'{"text":"hi"}') is None     # 普通 JSON
    assert webcast.decode(b"\x08\x01\x10\x02") is None   # 没有方法名的 protobuf
    assert webcast.decode(b"\x00\x00\x00\x1a") is None    # 心跳


def test_stream_items_uses_it_and_drops_heartbeats_on_a_live_connection():
    si = StreamItems()
    now = int(time.time())
    msgs = [
        WsMessage(0.0, False, 2, 0, _frame(_chat("甲", "开始了", now))),
        WsMessage(0.1, False, 2, 0, b"\x00\x00\x00\x1a\x00\x10\x00\x01"),   # 心跳：不当内容
        WsMessage(0.2, False, 2, 0, _frame(_chat("乙", "好看", now))),
    ]
    out = [r for m in msgs for r in si.feed("c1", m)]
    assert [(r["kind"], r["who"], r["text"]) for r in out] == [("弹幕", "甲", "开始了"), ("弹幕", "乙", "好看")]


# ---------- 带包头的帧（包头 + 压缩正文 + JSON 事件），内容里可能塞 base64 的 protobuf ----------
def _packet(body: bytes, head: int = 16) -> bytes:
    import struct
    return struct.pack(">IHHII", head + len(body), head, 0, 5, 0) + body


def test_framed_json_events_with_brotli_and_base64_protobuf():
    import base64
    import json

    import brotli

    now = int(time.time())
    danmu = {"cmd": "DANMU_MSG", "info": [[0, 1, 25, {"user": {"uid": 2752863, "base": {
        "name": "张三", "face": "https://img.example.test/face/1.jpg"}}}], "这把稳了", [2752863, "张三"],
        {"ts": now}]}
    enter_pb = _int(1, 2752864) + _str(2, "李四") + _sub(14, _str(2, "https://img.example.test/face/2.jpg"))
    enter = {"cmd": "INTERACT_WORD_V2", "data": {"pb": base64.b64encode(enter_pb).decode()}}
    stats = {"cmd": "ONLINE_RANK_COUNT", "data": {"count": 1234}}
    inner = b"".join(_packet(json.dumps(x, ensure_ascii=False).encode()) for x in (danmu, enter, stats))
    got = webcast.decode(_packet(brotli.compress(inner)))
    assert [(r["kind"], r.get("who"), r.get("text")) for r in got] == [("弹幕", "张三", "这把稳了"),
                                                                       ("互动", "李四", None)]
    assert got[0]["at"].startswith("20")


def test_frames_that_are_not_packets_are_left_alone():
    from cyber_worker.automation.netcap import packets

    assert packets.split(b"\x00\x00\x00\x05\x00\x10xyz") is None   # 包头说的长度和整帧对不上
    assert packets.split(b'{"a": 1}') is None


# ---------- IRC 文本（Twitch 等的聊天） ----------
def test_irc_privmsg_and_usernotice():
    from cyber_worker.automation.netcap import irc

    ms = int(time.time() * 1000)
    text = (f"@display-name=Zhang\\sSan;tmi-sent-ts={ms} :zhangsan!zhangsan@zhangsan.tmi.twitch.tv PRIVMSG #room :gg wp\r\n"
            f"@msg-id=subgift;display-name=LiSi;system-msg=LiSi\\sgifted\\sa\\ssub :tmi.twitch.tv USERNOTICE #room\r\n"
            ":tmi.twitch.tv PING :x\r\n")
    got = irc.decode(text)
    assert [(r["kind"], r["who"], r["text"]) for r in got] == [("弹幕", "Zhang San", "gg wp"),
                                                             ("礼物", "LiSi", "LiSi gifted a sub")]
    assert got[0]["at"].startswith("20")
    assert irc.decode('{"type": "ping"}') is None


def test_ids_and_timestamps_guessed_from_shapes_are_not_content():
    from cyber_worker.automation.netcap.stream_items import junk

    assert junk({"who": "JllxXQGYf0VcaDO6G2gwi", "text": "2026-12-14T16:10:36Z"})
    assert not junk({"who": "张三", "text": "主播唱得真好"})


# ---------- TARS（虎牙）：没有事件名，按编号认 ----------
def _tars_head(tag: int, kind: int) -> bytes:
    return bytes([tag << 4 | kind]) if tag < 15 else bytes([0xF0 | kind, tag])


def _tars_int(tag: int, n: int) -> bytes:
    return _tars_head(tag, 3) + n.to_bytes(8, "big", signed=True)


def _tars_str(tag: int, s: str) -> bytes:
    raw = s.encode()
    return _tars_head(tag, 6) + bytes([len(raw)]) + raw


def _tars_struct(tag: int, body: bytes) -> bytes:
    return _tars_head(tag, 10) + body + _tars_head(0, 11)


def _tars_bytes(tag: int, raw: bytes) -> bytes:
    return _tars_head(tag, 13) + _tars_head(0, 0) + _tars_head(0, 2) + len(raw).to_bytes(4, "big") + raw


def test_tars_push_with_numbered_events():
    from cyber_worker.automation.netcap import tars

    user = _tars_int(0, 1199573858576) + _tars_str(2, "张三") + _tars_str(4, "https://img.example.test/a.jpg")
    notice = _tars_struct(0, user) + _tars_int(1, 1099531627777) + _tars_str(3, "这球进了")
    push = _tars_int(0, 5) + _tars_int(1, 1400) + _tars_bytes(2, notice)
    frame = _tars_int(0, 7) + _tars_bytes(1, push)
    assert tars.decode(frame)[1][1] == 1400
    got = webcast.decode(frame, time.time())
    assert got == [{"kind": "弹幕", "method": "#1400", "who": "张三", "text": "这球进了"}]  # 用户 id 不当时间


def test_tars_rejects_random_bytes():
    import pytest

    from cyber_worker.automation.netcap import tars

    with pytest.raises(tars.TarsError):
        tars.decode(b"\x00\x04\x1d\x00\x02\x00\x0e")


# ---------- 「键@=值/」（斗鱼）----------
def _stt(body: str) -> bytes:
    import struct

    raw = body.encode() + b"\x00"
    n = len(raw) + 8
    return struct.pack("<IIHBB", n, n, 690, 0, 0) + raw


def test_stt_chat_enter_and_gift():
    ms = int(time.time() * 1000)
    frame = (_stt(f"type@=chatmsg/rid@=100/uid@=123/nn@=张三/txt@=主播好@S666/ic@=avatar_v3@S1.jpg/cst@={ms}/")
             + _stt("type@=uenter/rid@=100/uid@=124/nn@=李四/")
             + _stt("type@=dgb/rid@=100/uid@=125/nn@=王五/gfid@=824/gfcnt@=1/")
             + _stt("type@=mrkl/"))
    got = webcast.decode(frame, time.time())
    assert [(r["kind"], r.get("who"), r.get("text")) for r in got] == [
        ("弹幕", "张三", "主播好/666"), ("进场", "李四", None), ("礼物", "王五", None)]
    assert got[0]["at"].startswith("20")


# ---------- 快手系长连接（KLink）：AES 加密，钥匙从登录回复和握手里学 ----------
def _pb_field(n: int, v: int | bytes | str) -> bytes:
    def varint(x: int) -> bytes:
        out = b""
        while True:
            b, x = x & 0x7F, x >> 7
            out += bytes([b | (0x80 if x else 0)])
            if not x:
                return out
    if isinstance(v, int):
        return varint(n << 3) + varint(v)
    raw = v.encode() if isinstance(v, str) else v
    return varint(n << 3 | 2) + varint(len(raw)) + raw


def _klink_frame(uid: int, which: int, key: bytes, plain: bytes) -> bytes:
    import os
    import struct

    from Crypto.Cipher import AES

    iv = os.urandom(16)
    pad = 16 - len(plain) % 16
    body = iv + AES.new(key, AES.MODE_CBC, iv).encrypt(plain + bytes([pad]) * pad)
    head = _pb_field(1, 13) + _pb_field(2, uid) + _pb_field(8, which)
    return b"\xab\xcd\x00\x01" + struct.pack(">II", len(head), len(body)) + head + body


def test_klink_frames_are_decrypted_with_learned_keys():
    import base64
    import gzip

    from cyber_worker.automation.netcap.model import WsMessage
    from cyber_worker.automation.netcap.stream_items import StreamItems

    login, session = b"k" * 16, b"s" * 16
    items = StreamItems()
    items.klink.learn({"result": 0, "acSecurity": base64.b64encode(login).decode(), "userId": 42})
    register = _pb_field(1, "Basic.Register") + _pb_field(4, _pb_field(2, session) + _pb_field(3, 7))
    user = _pb_field(1, 1388277) + _pb_field(2, "张三") + _pb_field(3, _pb_field(1, "unknown") + _pb_field(2, "https://img.example.test/a.jpg"))
    comment = _pb_field(1, "这球进了") + _pb_field(2, int(time.time() * 1000)) + _pb_field(3, user)
    signal = _pb_field(1, _pb_field(1, "CommonActionSignalComment") + _pb_field(2, comment))
    message = _pb_field(1, "ActionSignal") + _pb_field(2, 2) + _pb_field(3, gzip.compress(signal))
    push = _pb_field(1, "Push.Message") + _pb_field(4, message)
    now = time.time()
    assert items.feed("c1", WsMessage(now, False, 2, 0, _klink_frame(42, 1, login, register))) == []
    got = items.feed("c1", WsMessage(now, False, 2, 0, _klink_frame(42, 2, session, push)))
    assert [(g["kind"], g["who"], g["text"]) for g in got] == [("弹幕", "张三", "这球进了")]
    assert items.feed("c2", WsMessage(now, False, 2, 0, _klink_frame(42, 2, session, push))) == []  # 别的连接没握过手


def test_namespaced_json_events_and_badges_with_pictures():
    sender = {"id": 58384335, "username": "Ker_", "identity": {"badges_v2": [
        {"name": "level", "badge_type": "global", "image_url": "https://cdn.example.test/badges/21.png"}]}}
    inner = json.dumps({"id": "b4f0", "content": "this is a great song", "type": "message",
                        "created_at": "2026-12-14T16:59:40+00:00", "sender": sender})
    frame = json.dumps({"push": {"channel": "chatrooms.1.v2", "pub": {"data": {
        "event": "App\\Events\\ChatMessageEvent", "data": inner}}}}).encode()
    got = webcast.decode(frame)
    assert [(g["kind"], g["who"], g["text"]) for g in got] == [("弹幕", "Ker_", "this is a great song")]
